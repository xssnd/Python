#!/usr/bin/env python3
"""
Automated Post-Reboot Sanity Checker
Cross-platform boot-time checks for mounts, services, and TCP listeners.
Read-only by default: this tool never mounts filesystems or starts services.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import platform
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen


DEFAULT_CONFIG = {
    "startup_grace_seconds": 30,
    "retry_interval_seconds": 5,
    "checks": {
        "mounts": [],
        "services": [],
        "ports": []
    },
    "notifications": {"webhook_url": ""}
}


def load_config(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Cannot read config {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("Configuration root must be a JSON object.")
    merged = dict(DEFAULT_CONFIG)
    merged.update(data)
    checks = merged.get("checks")
    if not isinstance(checks, dict):
        raise ValueError("'checks' must be an object.")
    for key in ("mounts", "services", "ports"):
        if not isinstance(checks.get(key, []), list):
            raise ValueError(f"checks.{key} must be a list.")
    for key in ("startup_grace_seconds", "retry_interval_seconds"):
        value = merged.get(key)
        if not isinstance(value, (int, float)) or value < 0:
            raise ValueError(f"{key} must be a non-negative number.")
    return merged


def run_command(args: list[str], timeout: int = 8) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)


def check_mount(item: dict[str, Any]) -> dict[str, Any]:
    name = str(item.get("name") or item.get("path") or "unnamed mount")
    raw_path = item.get("path")
    if not isinstance(raw_path, str) or not raw_path.strip():
        return {"type": "mount", "name": name, "status": "ERROR", "detail": "Missing path"}
    path = Path(os.path.expandvars(os.path.expanduser(raw_path)))
    if platform.system() == "Windows" and len(raw_path) >= 2 and raw_path[1] == ":":
        ok = path.exists()
        detail = "Drive/path is accessible" if ok else "Drive/path is not accessible"
    else:
        ok = path.exists() and path.is_dir() and os.path.ismount(str(path))
        detail = "Filesystem is mounted" if ok else "Path is missing or is not a mount point"
    expected = item.get("expected_source")
    if ok and expected and platform.system() != "Windows":
        try:
            mounts = Path("/proc/self/mounts").read_text(encoding="utf-8", errors="replace")
            matching = [line.split() for line in mounts.splitlines() if len(line.split()) >= 2
                        and line.split()[1].replace("\\040", " ") == str(path)]
            if matching and expected not in matching[-1][0]:
                ok, detail = False, f"Mounted source mismatch (expected {expected})"
        except OSError:
            detail += "; source verification unavailable"
    return {"type": "mount", "name": name, "target": str(path),
            "status": "OK" if ok else "FAIL", "detail": detail}


def check_service(item: dict[str, Any]) -> dict[str, Any]:
    name = str(item.get("name", "")).strip()
    if not name:
        return {"type": "service", "name": "unnamed service", "status": "ERROR",
                "detail": "Missing service name"}
    system = platform.system()
    try:
        if system == "Windows":
            ps = f"$s=Get-Service -Name '{name.replace(chr(39), chr(39)*2)}' -ErrorAction Stop; $s.Status"
            result = run_command(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps])
            active = result.returncode == 0 and "Running" in result.stdout
            detail = result.stdout.strip() or result.stderr.strip() or "Service not found"
        elif system == "Linux":
            result = run_command(["systemctl", "is-active", name])
            active = result.returncode == 0 and result.stdout.strip() == "active"
            detail = result.stdout.strip() or result.stderr.strip() or "systemctl returned no status"
        else:
            return {"type": "service", "name": name, "status": "SKIP",
                    "detail": f"Service checks unsupported on {system}"}
    except (OSError, subprocess.TimeoutExpired) as exc:
        active, detail = False, str(exc)
    return {"type": "service", "name": name, "status": "OK" if active else "FAIL",
            "detail": detail}


def check_port(item: dict[str, Any], timeout: float = 2.0) -> dict[str, Any]:
    host = str(item.get("host", "127.0.0.1"))
    name = str(item.get("name") or f"{host}:{item.get('port', '')}")
    try:
        port = int(item["port"])
        if not 1 <= port <= 65535:
            raise ValueError("port must be between 1 and 65535")
        with socket.create_connection((host, port), timeout=timeout):
            return {"type": "port", "name": name, "target": f"{host}:{port}",
                    "status": "OK", "detail": "TCP connection succeeded"}
    except (KeyError, TypeError, ValueError, OSError) as exc:
        return {"type": "port", "name": name, "target": f"{host}:{item.get('port', '?')}",
                "status": "FAIL", "detail": str(exc)}


def run_checks(config: dict[str, Any]) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    checks = config["checks"]
    for item in checks.get("mounts", []):
        results.append(check_mount(item if isinstance(item, dict) else {}))
    for item in checks.get("services", []):
        results.append(check_service(item if isinstance(item, dict) else {}))
    for item in checks.get("ports", []):
        results.append(check_port(item if isinstance(item, dict) else {}))
    return results


def notify_webhook(url: str, payload: dict[str, Any], timeout: int = 5) -> str:
    if not url:
        return ""
    try:
        body = json.dumps(payload).encode("utf-8")
        request = Request(url, data=body, headers={"Content-Type": "application/json"},
                          method="POST")
        with urlopen(request, timeout=timeout) as response:
            return f"Webhook HTTP {response.status}"
    except Exception as exc:
        return f"Webhook failed: {exc}"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Verify mounts, services and application TCP ports after system boot.")
    parser.add_argument("-c", "--config", default=str(Path(__file__).with_name("config.json")))
    parser.add_argument("--grace-period", type=float, help="Override startup grace period in seconds")
    parser.add_argument("--json", dest="json_output", action="store_true", help="Print JSON report")
    parser.add_argument("--csv", metavar="FILE", help="Write results to a CSV file")
    parser.add_argument("--no-wait", action="store_true", help="Run checks immediately")
    args = parser.parse_args()

    try:
        config = load_config(Path(args.config))
    except ValueError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2

    grace = args.grace_period if args.grace_period is not None else config["startup_grace_seconds"]
    if grace < 0:
        parser.error("--grace-period cannot be negative")
    if not args.no_wait and grace:
        time.sleep(grace)

    interval = float(config["retry_interval_seconds"])
    # Retry the full check set while any check is failing; stop after bounded attempts.
    max_attempts = int(config.get("retry_attempts", 3))
    max_attempts = max(1, min(max_attempts, 20))
    results: list[dict[str, Any]] = []
    for attempt in range(max_attempts):
        results = run_checks(config)
        if all(row["status"] in ("OK", "SKIP") for row in results):
            break
        if attempt + 1 < max_attempts and interval:
            time.sleep(interval)

    failed = [row for row in results if row["status"] not in ("OK", "SKIP")]
    report = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "hostname": platform.node(),
        "platform": platform.platform(),
        "overall_status": "FAIL" if failed else "OK",
        "checked": len(results),
        "failed": len(failed),
        "results": results
    }

    if args.json_output:
        print(json.dumps(report, indent=2))
    else:
        print(f"\nPost-Reboot Sanity Check | {report['hostname']} | {report['timestamp']}")
        print("-" * 76)
        for row in results:
            print(f"[{row['status']:5}] {row['type']:7} {row['name']}: {row['detail']}")
        print("-" * 76)
        print(f"Overall: {report['overall_status']} ({len(results) - len(failed)}/{len(results)} passed)")

    if args.csv:
        try:
            with open(args.csv, "w", newline="", encoding="utf-8") as handle:
                fields = ["type", "name", "target", "status", "detail"]
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                writer.writerows(results)
        except OSError as exc:
            print(f"Cannot write CSV: {exc}", file=sys.stderr)
            return 2

    message = notify_webhook(str(config.get("notifications", {}).get("webhook_url", "")), report)
    if message:
        print(message, file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
