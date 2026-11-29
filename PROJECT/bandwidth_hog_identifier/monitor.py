#!/usr/bin/env python3
"""
Bandwidth Hog Identifier — correlate observed network packets with local processes.

Packet capture is optional and requires Scapy plus elevated capture permissions.
This tool only observes packet metadata (addresses, ports, lengths); it does not
inspect application payloads. Attribution is best-effort: short-lived sockets,
UDP sockets, NAT, and shared endpoints may not map to a PID.
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import platform
import signal
import socket
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    import psutil
except ImportError:
    psutil = None

VERSION = "1.0.0"
LOG = logging.getLogger("bandwidth_hog_identifier")


def require_psutil() -> None:
    if psutil is None:
        raise SystemExit("Missing dependency: psutil. Install with: python -m pip install psutil")


def normalize_endpoint(ip: str, port: int) -> tuple[str, int]:
    # Normalize IPv4-mapped IPv6 addresses so socket and packet tuples match.
    if ip.startswith("::ffff:"):
        ip = ip.split("::ffff:", 1)[1]
    return ip, int(port)


def socket_pid_map() -> dict[tuple, tuple[int, str]]:
    """Build a best-effort map of local socket tuples to PID/process names."""
    require_psutil()
    mapping: dict[tuple, tuple[int, str]] = {}
    try:
        connections = psutil.net_connections(kind="inet")
    except (psutil.AccessDenied, OSError) as exc:
        LOG.warning("Cannot enumerate sockets (%s); run elevated for better attribution.", exc)
        return mapping

    for conn in connections:
        if not conn.pid or not conn.laddr:
            continue
        try:
            pid = int(conn.pid)
            proc_name = psutil.Process(pid).name()
            local = normalize_endpoint(conn.laddr.ip, conn.laddr.port)
            mapping[(local,)] = (pid, proc_name)
            if conn.raddr:
                remote = normalize_endpoint(conn.raddr.ip, conn.raddr.port)
                mapping[(local, remote)] = (pid, proc_name)
                mapping[(remote, local)] = (pid, proc_name)
        except (psutil.NoSuchProcess, psutil.AccessDenied, AttributeError, ValueError):
            continue
    return mapping


def resolve_pid(packet_tuple: tuple, mapping: dict[tuple, tuple[int, str]]) -> tuple[int | None, str]:
    src, sport, dst, dport = packet_tuple
    source = normalize_endpoint(src, sport)
    destination = normalize_endpoint(dst, dport)
    candidates = ((source, destination), (destination, source), (source,), (destination,))
    for key in candidates:
        found = mapping.get(key)
        if found:
            return found
    return None, "Unattributed / socket not found"


def fmt_bytes(value: float) -> str:
    units = ("B", "KB", "MB", "GB", "TB")
    amount = float(value)
    for unit in units:
        if amount < 1024 or unit == units[-1]:
            return f"{amount:.1f} {unit}"
        amount /= 1024
    return f"{amount:.1f} TB"


def fmt_rate(value: float) -> str:
    return f"{fmt_bytes(value)}/s"


class HogMonitor:
    def __init__(self, interface: str | None, interval: float, threshold_mbps: float | None):
        self.interface = interface
        self.interval = interval
        self.threshold_mbps = threshold_mbps
        self.running = True
        self.totals: dict[tuple[int | None, str], int] = defaultdict(int)
        self.last_refresh = 0.0
        self.pid_map: dict[tuple, tuple[int, str]] = {}
        self.last_totals: dict[tuple[int | None, str], int] = {}
        self.last_time = time.monotonic()
        self.rows: list[dict[str, Any]] = []
        self.sniffer = None

    def refresh_map(self) -> None:
        self.pid_map = socket_pid_map()
        self.last_refresh = time.monotonic()

    def packet_handler(self, packet: Any) -> None:
        try:
            from scapy.layers.inet import IP, TCP, UDP
            from scapy.layers.inet6 import IPv6
            if IP in packet:
                ip = packet[IP]
                src, dst = ip.src, ip.dst
            elif IPv6 in packet:
                ip = packet[IPv6]
                src, dst = ip.src, ip.dst
            else:
                return
            if TCP in packet:
                sport, dport = int(packet[TCP].sport), int(packet[TCP].dport)
            elif UDP in packet:
                sport, dport = int(packet[UDP].sport), int(packet[UDP].dport)
            else:
                return
            if time.monotonic() - self.last_refresh > 2:
                self.refresh_map()
            pid, name = resolve_pid((src, sport, dst, dport), self.pid_map)
            self.totals[(pid, name)] += int(len(packet))
        except Exception as exc:
            LOG.debug("Packet processing skipped: %s", exc)

    def stop(self, *_: Any) -> None:
        self.running = False

    def start_capture(self) -> None:
        try:
            from scapy.all import sniff
        except ImportError as exc:
            raise SystemExit("Scapy is required for packet capture. Install: pip install scapy") from exc
        self.refresh_map()
        LOG.info("Starting packet capture on %s", self.interface or "default interface")
        # Run capture in a daemon thread so Ctrl+C and duration handling remain responsive.
        from threading import Thread
        self.sniffer = Thread(
            target=lambda: sniff(iface=self.interface, prn=self.packet_handler, store=False,
                              stop_filter=lambda _: not self.running),
            daemon=True,
        )
        self.sniffer.start()

    def sample(self) -> list[dict[str, Any]]:
        now = time.monotonic()
        elapsed = max(now - self.last_time, 0.001)
        current = dict(self.totals)
        keys = set(current) | set(self.last_totals)
        records = []
        for key in keys:
            total = current.get(key, 0)
            previous = self.last_totals.get(key, 0)
            delta = max(0, total - previous)
            pid, name = key
            records.append({"pid": pid, "process": name, "bytes_total": total,
                           "bytes_interval": delta, "bytes_per_sec": delta / elapsed,
                           "timestamp": datetime.now(timezone.utc).isoformat()})
        self.last_totals = current
        self.last_time = now
        return sorted(records, key=lambda r: r["bytes_per_sec"], reverse=True)

    def run(self, duration: float | None, json_output: bool, export_path: str | None,
            export_format: str, top: int) -> None:
        self.start_capture()
        start = time.monotonic()
        if export_path:
            Path(export_path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        csv_writer = None
        csv_file = None
        if export_path and export_format == "csv":
            csv_file = open(Path(export_path).expanduser(), "a", newline="", encoding="utf-8")
            csv_writer = csv.DictWriter(csv_file, fieldnames=["timestamp", "pid", "process", "bytes_total",
                "bytes_interval", "bytes_per_sec"])
            if csv_file.tell() == 0:
                csv_writer.writeheader()

        try:
            while self.running and (duration is None or time.monotonic() - start < duration):
                time.sleep(self.interval)
                rows = self.sample()
                if json_output:
                    for row in rows:
                        print(json.dumps(row, ensure_ascii=False))
                else:
                    self.display(rows, top)
                if self.threshold_mbps:
                    for row in rows:
                        mbps = row["bytes_per_sec"] * 8 / 1_000_000
                        if mbps >= self.threshold_mbps:
                            print(f"ALERT: {row['process']} (PID {row['pid']}) at {mbps:.2f} Mbps")
                if export_path:
                    if export_format == "jsonl":
                        with open(Path(export_path).expanduser(), "a", encoding="utf-8") as out:
                            for row in rows:
                                out.write(json.dumps(row, ensure_ascii=False) + "\n")
                    else:
                        for row in rows:
                            csv_writer.writerow(row)
                        csv_file.flush()
        except KeyboardInterrupt:
            self.stop()
        finally:
            self.stop()
            if csv_file:
                csv_file.close()
            print("\nCapture stopped.")

    def display(self, rows: list[dict[str, Any]], top: int) -> None:
        try:
            from rich.console import Console
            from rich.table import Table
            from rich.live import Live
            table = Table(title="Bandwidth Hog Identifier — live process traffic")
            table.add_column("PID", justify="right")
            table.add_column("Process")
            table.add_column("Rate", justify="right")
            table.add_column("Interval", justify="right")
            table.add_column("Observed total", justify="right")
            for row in rows[:top]:
                table.add_row(str(row["pid"] or "—"), row["process"], fmt_rate(row["bytes_per_sec"]),
                             fmt_bytes(row["bytes_interval"]), fmt_bytes(row["bytes_total"]))
            Console().print(table)
        except ImportError:
            print("\nPID       PROCESS                         RATE           INTERVAL       TOTAL")
            for row in rows[:top]:
                print(f"{str(row['pid'] or '—'):<9} {row['process'][:28]:<28} "
                      f"{fmt_rate(row['bytes_per_sec']):>13} {fmt_bytes(row['bytes_interval']):>13} "
                      f"{fmt_bytes(row['bytes_total']):>13}")


def list_interfaces() -> None:
    require_psutil()
    stats = psutil.net_if_stats()
    print("Interfaces:")
    for name, stat in sorted(stats.items()):
        print(f"  {name:<20} {'UP' if stat.isup else 'DOWN'}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Best-effort real-time network traffic attribution by process/PID.")
    parser.add_argument("-i", "--interface", help="Capture interface name (default: Scapy's default)")
    parser.add_argument("--list-interfaces", action="store_true", help="List network interfaces and exit")
    parser.add_argument("--interval", type=float, default=1.0, help="Refresh interval in seconds (default: 1)")
    parser.add_argument("--duration", type=float, help="Stop after N seconds")
    parser.add_argument("--threshold-mbps", type=float, help="Alert when a process reaches this Mbps")
    parser.add_argument("--top", type=int, default=15, help="Show top N processes (default: 15)")
    parser.add_argument("--json", action="store_true", help="Emit JSON Lines instead of dashboard")
    parser.add_argument("--export", help="Append data to CSV or JSONL file")
    parser.add_argument("--format", choices=("csv", "jsonl"), default="csv", help="Export format (default: csv)")
    parser.add_argument("--log-file", help="Optional diagnostic log file")
    parser.add_argument("--verbose", action="store_true", help="Enable debug logging")
    parser.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if args.interval <= 0 or args.top <= 0 or (args.duration is not None and args.duration <= 0):
        parser.error("--interval, --top, and --duration must be positive")
    if args.threshold_mbps is not None and args.threshold_mbps <= 0:
        parser.error("--threshold-mbps must be positive")
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        filename=args.log_file, format="%(asctime)s %(levelname)s %(message)s")
    require_psutil()
    if args.list_interfaces:
        list_interfaces()
        return 0
    monitor = HogMonitor(args.interface, args.interval, args.threshold_mbps)
    signal.signal(signal.SIGINT, monitor.stop)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, monitor.stop)
    monitor.run(args.duration, args.json, args.export, args.format, args.top)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
