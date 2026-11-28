#!/usr/bin/env python3
"""Cross-platform NTP drift checker with optional time-service resync."""
from __future__ import annotations

import argparse
import json
import math
import os
import platform
import socket
import struct
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

VERSION = "1.0.0"
DEFAULT_SERVERS = ["time.cloudflare.com", "time.google.com", "pool.ntp.org"]
NTP_EPOCH = 2208988800
PACKET_LEN = 48


def ntp_timestamp(unix_time: float) -> tuple[int, int]:
    value = unix_time + NTP_EPOCH
    seconds = int(value)
    fraction = int((value - seconds) * (2**32))
    return seconds, fraction


def from_ntp(seconds: int, fraction: int) -> float:
    return seconds - NTP_EPOCH + fraction / (2**32)


def query_ntp(server: str, timeout: float = 2.5) -> dict:
    packet = bytearray(PACKET_LEN)
    packet[0] = 0x23  # LI=0, VN=4, mode=3 (client)
    t1 = time.time()
    sec, frac = ntp_timestamp(t1)
    struct.pack_into("!II", packet, 40, sec, frac)
    with socket.socket(socket.AF_INET if ":" not in server else socket.AF_INET6, socket.SOCK_DGRAM) as sock:
        sock.settimeout(timeout)
        sock.sendto(packet, (server, 123))
        response, _ = sock.recvfrom(512)
    t4 = time.time()
    if len(response) < PACKET_LEN:
        raise RuntimeError("Short NTP response")
    li, vn, mode = response[0] >> 6, (response[0] >> 3) & 7, response[0] & 7
    stratum = response[1]
    if mode != 4 or vn not in (3, 4) or li == 3:
        raise RuntimeError("Invalid NTP response mode/version or unsynchronized server")
    if stratum == 0 or stratum > 16:
        raise RuntimeError(f"Invalid/unusable NTP stratum {stratum}")
    t2 = from_ntp(*struct.unpack_from("!II", response, 32))
    t3 = from_ntp(*struct.unpack_from("!II", response, 40))
    offset = ((t2 - t1) + (t3 - t4)) / 2
    delay = (t4 - t1) - (t3 - t2)
    return {"server": server, "stratum": stratum, "offset_seconds": offset,
            "delay_seconds": delay, "sample_time_utc": datetime.now(timezone.utc).isoformat()}


def send_webhook(url: str, payload: dict, timeout: float = 5.0) -> None:
    data = json.dumps(payload).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as response:
        if response.status < 200 or response.status >= 300:
            raise RuntimeError(f"Webhook returned HTTP {response.status}")


def correct_time() -> tuple[bool, str]:
    os_name = platform.system().lower()
    if os_name == "windows":
        command = ["w32tm", "/resync"]
    elif os_name == "linux":
        if shutil_which("timedatectl"):
            command = ["timedatectl", "set-ntp", "true"]
            try:
                subprocess.run(command, check=True, capture_output=True, text=True, timeout=15)
                resync = shutil_which("chronyc")
                if resync:
                    subprocess.run([resync, "makestep"], capture_output=True, text=True, timeout=15)
                return True, "Enabled system NTP synchronization; requested daemon resync where available."
            except subprocess.CalledProcessError as exc:
                return False, (exc.stderr or exc.stdout or str(exc)).strip()
        return False, "timedatectl not found; no supported resync command available."
    elif os_name == "darwin":
        command = ["sudo", "sntp", "-sS", "time.apple.com"]
    else:
        return False, f"Automatic resync unsupported on {platform.system()}."
    try:
        subprocess.run(command, check=True, capture_output=True, text=True, timeout=20)
        return True, "Resync command completed."
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        detail = getattr(exc, "stderr", None) or str(exc)
        return False, str(detail).strip()


def shutil_which(command: str) -> str | None:
    import shutil
    return shutil.which(command)


def load_config(path: str | None) -> dict:
    if not path:
        return {}
    p = Path(path).expanduser()
    with p.open(encoding="utf-8") as f:
        cfg = json.load(f)
    if not isinstance(cfg, dict):
        raise ValueError("Configuration must be a JSON object.")
    return cfg


def main() -> int:
    parser = argparse.ArgumentParser(description="Measure system clock drift against NTP servers; optional safe resync.")
    parser.add_argument("--server", action="append", help="NTP host (repeatable; overrides config/default list)")
    parser.add_argument("--config", help="Optional JSON configuration file")
    parser.add_argument("--threshold", type=float, help="Alert threshold in seconds (default 1.0)")
    parser.add_argument("--timeout", type=float, default=2.5, help="NTP query timeout seconds (default 2.5)")
    parser.add_argument("--json", action="store_true", help="Print JSON output")
    parser.add_argument("--correct", action="store_true", help="Request system time service resync (requires --apply)")
    parser.add_argument("--apply", action="store_true", help="Confirm changes to time synchronization service")
    parser.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    args = parser.parse_args()

    if args.correct and not args.apply:
        parser.error("--correct requires --apply; no system changes are made without explicit confirmation.")
    if args.timeout <= 0:
        parser.error("--timeout must be positive")

    try:
        cfg = load_config(args.config)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print(f"Config error: {exc}", file=sys.stderr)
        return 2

    servers = args.server or cfg.get("servers") or DEFAULT_SERVERS
    threshold = args.threshold if args.threshold is not None else float(cfg.get("threshold_seconds", 1.0))
    if threshold < 0 or not math.isfinite(threshold):
        parser.error("threshold must be finite and non-negative")
    results, errors = [], []
    for server in servers:
        try:
            results.append(query_ntp(str(server), args.timeout))
        except (OSError, RuntimeError, ValueError, socket.timeout) as exc:
            errors.append({"server": str(server), "error": str(exc)})

    usable = [r for r in results if math.isfinite(r["offset_seconds"])]
    offsets = [r["offset_seconds"] for r in usable]
    # Median helps reduce the influence of a single slow or skewed responder.
    drift = sorted(offsets)[len(offsets)//2] if offsets else None
    if offsets and len(offsets) % 2 == 0:
        drift = (sorted(offsets)[len(offsets)//2 - 1] + sorted(offsets)[len(offsets)//2]) / 2
    status = "OK" if drift is not None and abs(drift) <= threshold else "ALERT"
    payload = {"tool": "Automated NTP Time-Drift Corrector & Alerter", "version": VERSION,
               "checked_at_utc": datetime.now(timezone.utc).isoformat(), "hostname": socket.gethostname(),
               "platform": platform.platform(), "threshold_seconds": threshold,
               "median_offset_seconds": drift, "status": status, "samples": results, "errors": errors,
               "correction_requested": bool(args.correct), "correction_result": None}

    if args.correct:
        success, message = correct_time()
        payload["correction_result"] = {"success": success, "message": message}
        # Re-measure after requested service resync.
        time.sleep(1)
        post, post_errors = [], []
        for server in servers:
            try:
                post.append(query_ntp(str(server), args.timeout))
            except (OSError, RuntimeError, ValueError, socket.timeout) as exc:
                post_errors.append({"server": str(server), "error": str(exc)})
        post_offsets = sorted(r["offset_seconds"] for r in post)
        post_drift = None
        if post_offsets:
            n = len(post_offsets)
            post_drift = post_offsets[n//2] if n % 2 else (post_offsets[n//2-1]+post_offsets[n//2])/2
        payload["post_resync_samples"] = post
        payload["post_resync_errors"] = post_errors
        payload["post_resync_median_offset_seconds"] = post_drift

    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(f"NTP Drift Check | {payload['checked_at_utc']} | {socket.gethostname()}")
        print(f"Threshold: {threshold:.3f}s | Status: {status}")
        if drift is None:
            print("No valid NTP measurements. Check network/firewall (UDP 123) and server reachability.")
        else:
            print(f"Median offset: {drift:+.6f}s ({drift*1000:+.2f} ms)")
        for sample in results:
            print(f"  {sample['server']:<28} stratum={sample['stratum']:<2} offset={sample['offset_seconds']:+.6f}s delay={sample['delay_seconds']:.6f}s")
        for error in errors:
            print(f"  ERROR {error['server']}: {error['error']}")
        if payload["correction_result"]:
            print(f"Resync: {payload['correction_result']['success']} - {payload['correction_result']['message']}")
        if payload.get("post_resync_median_offset_seconds") is not None:
            print(f"Post-resync median: {payload['post_resync_median_offset_seconds']:+.6f}s")

    webhook = cfg.get("webhook_url") or os.environ.get("NTP_DRIFT_WEBHOOK_URL")
    if status == "ALERT" and webhook:
        try:
            send_webhook(webhook, payload)
            if not args.json:
                print("Alert webhook delivered.")
        except Exception as exc:
            print(f"Webhook delivery failed: {exc}", file=sys.stderr)
    return 0 if status == "OK" else 1


if __name__ == "__main__":
    raise SystemExit(main())
