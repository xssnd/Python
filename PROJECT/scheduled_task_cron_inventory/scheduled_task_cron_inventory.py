#!/usr/bin/env python3
"""
Scheduled Task & Cron Job Inventory (STCI)
Read-only inventory and security review of cron, systemd timers, and Windows tasks.
Python 3.9+, standard library only.
"""
from __future__ import annotations
import argparse, csv, datetime as dt, json, os, platform, re, shlex, subprocess, sys
from pathlib import Path
from typing import Any

VERSION = "1.0.0"
FIELDS = ["platform", "source", "name", "owner", "schedule", "command", "enabled", "details", "risk"]

def run(cmd: list[str], timeout: int = 20) -> str:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
        return p.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""

def add(items: list[dict[str, Any]], source: str, name: str, owner: str,
        schedule: str = "", command: str = "", enabled: str = "unknown", details: str = "") -> None:
    risk = []
    if owner.lower() in {"root", "system", "nt authority\\system", "administrator"}:
        risk.append("privileged-owner")
    if re.search(r"(curl|wget).{0,160}\|\s*(sh|bash)|\b(base64\s+-d|nc\s+-e|chmod\s+[0-7]*7[0-7]{2})\b", command, re.I):
        risk.append("suspicious-command-pattern")
    if command and any(x in command.lower() for x in ("/tmp/", "/dev/shm/", "powershell -enc", "encodedcommand")):
        risk.append("unusual-execution-path-or-encoding")
    items.append(dict(platform=platform.system(), source=source, name=name, owner=owner or "unknown",
                      schedule=schedule, command=command, enabled=enabled, details=details,
                      risk=";".join(risk) or "none"))

def linux_inventory(items: list[dict[str, Any]]) -> None:
    # User crontabs: enumerate account names; crontab -l is read-only.
    try:
        import pwd
        users = [(u.pw_name, u.pw_uid) for u in pwd.getpwall()]
    except Exception:
        users = []
    for user, uid in users:
        if uid >= 1000 or user == "root":
            text = run(["crontab", "-l", "-u", user])
            for n, line in enumerate(text.splitlines(), 1):
                s = line.strip()
                if not s or s.startswith("#") or s.startswith("MAILTO=") or s.startswith("SHELL="):
                    continue
                add(items, "user-crontab", f"{user}:line-{n}", user, s.split(None, 5)[0:5].__str__(),
                    s.split(None, 5)[5] if len(s.split(None, 5)) > 5 else "", "enabled", f"uid={uid}")
    # System cron files
    paths = [Path("/etc/crontab"), Path("/etc/cron.d")]
    for path in paths:
        candidates = [path] if path.is_file() else sorted(path.glob("*")) if path.is_dir() else []
        for file in candidates:
            if not file.is_file():
                continue
            try:
                for n, line in enumerate(file.read_text(errors="replace").splitlines(), 1):
                    s = line.strip()
                    if not s or s.startswith("#") or s.startswith("SHELL=") or s.startswith("PATH="):
                        continue
                    parts = s.split(None, 6)
                    if len(parts) >= 7:
                        sched, owner, command = " ".join(parts[:5]), parts[5], parts[6]
                    else:
                        sched, owner, command = s, "unknown", ""
                    add(items, "system-cron", f"{file}:{n}", owner, sched, command, "enabled")
            except OSError:
                continue
    # Periodic cron directories (scripts are represented as file execution entries)
    for directory in ("/etc/cron.hourly", "/etc/cron.daily", "/etc/cron.weekly", "/etc/cron.monthly"):
        p = Path(directory)
        if p.is_dir():
            for f in sorted(p.iterdir()):
                if f.is_file():
                    add(items, "cron-periodic", str(f), "root", p.name, str(f), "enabled",
                        f"mode={oct(f.stat().st_mode & 0o777)}")
    # systemd timers, with associated service metadata where available
    timers = run(["systemctl", "list-timers", "--all", "--no-legend", "--no-pager"])
    for line in timers.splitlines():
        cols = line.split()
        if not cols:
            continue
        timer = next((c for c in cols if c.endswith(".timer")), cols[-1])
        show = run(["systemctl", "show", timer, "--no-pager",
                    "-p", "Unit", "-p", "User", "-p", "TimersCalendar", "-p", "TimersMonotonic",
                    "-p", "ExecStart", "-p", "ActiveState", "-p", "UnitFileState"])
        props = dict(x.split("=", 1) for x in show.splitlines() if "=" in x)
        unit = props.get("Unit", "")
        add(items, "systemd-timer", timer, props.get("User") or "root",
            props.get("TimersCalendar") or props.get("TimersMonotonic") or "see systemctl list-timers",
            props.get("ExecStart", ""), props.get("ActiveState", "unknown"),
            f"unit={unit}; unit-file-state={props.get('UnitFileState','unknown')}")

def windows_inventory(items: list[dict[str, Any]]) -> None:
    # PowerShell is invoked with a fixed script; no task action is executed.
    ps = r"""
$ErrorActionPreference='SilentlyContinue'
Get-ScheduledTask | ForEach-Object {
  $t=$_
  $info=Get-ScheduledTaskInfo -TaskName $t.TaskName -TaskPath $t.TaskPath
  [pscustomobject]@{
    name=($t.TaskPath+$t.TaskName); owner=$t.Principal.UserId
    enabled=$t.Settings.Enabled; state=$t.State
    triggers=(@($t.Triggers | ForEach-Object { $_.ToString() }) -join '; ')
    actions=(@($t.Actions | ForEach-Object { ($_.Execute+' '+$_.Arguments).Trim() }) -join '; ')
    lastRun=$info.LastRunTime; nextRun=$info.NextRunTime; result=$info.LastTaskResult
  }
} | ConvertTo-Json -Depth 5 -Compress
"""
    raw = run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps], timeout=60)
    if not raw:
        print("Warning: PowerShell ScheduledTasks query unavailable.", file=sys.stderr)
        return
    try:
        data = json.loads(raw)
        if isinstance(data, dict): data = [data]
        for t in data:
            add(items, "windows-task-scheduler", str(t.get("name", "")),
                str(t.get("owner") or "unknown"), str(t.get("triggers") or ""),
                str(t.get("actions") or ""), str(t.get("enabled", "unknown")),
                f"state={t.get('state')}; lastRun={t.get('lastRun')}; nextRun={t.get('nextRun')}; lastResult={t.get('result')}")
    except (ValueError, TypeError) as e:
        print(f"Warning: could not parse PowerShell output: {e}", file=sys.stderr)

def write_output(items: list[dict[str, Any]], fmt: str, path: str | None) -> None:
    if fmt == "json":
        data = json.dumps(items, indent=2, ensure_ascii=False)
    elif fmt == "csv":
        import io
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader(); w.writerows(items); data = buf.getvalue()
    else:
        lines = [f"{'SOURCE':22} {'OWNER':20} {'NAME':42} {'RISK':34}", "-"*122]
        for x in items:
            lines.append(f"{x['source'][:22]:22} {x['owner'][:20]:20} {x['name'][:42]:42} {x['risk'][:34]:34}")
        data = "\n".join(lines) + f"\n\nTotal: {len(items)} task(s)"
    if path:
        Path(path).write_text(data + ("" if data.endswith("\n") else "\n"), encoding="utf-8")
        print(f"Report saved: {path}")
    else:
        print(data)

def compare_baseline(items: list[dict[str, Any]], baseline: str) -> None:
    try:
        old = json.loads(Path(baseline).read_text(encoding="utf-8"))
        key = lambda x: (x.get("source"), x.get("name"), x.get("owner"), x.get("schedule"), x.get("command"))
        before, after = {key(x): x for x in old}, {key(x): x for x in items}
        for label, keys in (("ADDED", after.keys()-before.keys()), ("REMOVED", before.keys()-after.keys())):
            for k in sorted(keys, key=str): print(f"{label}: {k[1]} (owner={k[2]}, source={k[0]})")
        if before.keys() == after.keys(): print("No inventory changes detected.")
    except (OSError, ValueError, TypeError) as e:
        print(f"Baseline comparison failed: {e}", file=sys.stderr)

def main() -> int:
    p = argparse.ArgumentParser(description="Read-only inventory and security audit of scheduled execution.")
    p.add_argument("--format", choices=("table","json","csv"), default="table")
    p.add_argument("--output", help="Write report to file instead of stdout")
    p.add_argument("--baseline", help="Compare inventory against a prior JSON report")
    p.add_argument("--version", action="version", version=VERSION)
    args = p.parse_args()
    items: list[dict[str, Any]] = []
    system = platform.system()
    if system == "Linux": linux_inventory(items)
    elif system == "Windows": windows_inventory(items)
    else:
        print(f"Unsupported platform: {system}. Supported: Linux and Windows.", file=sys.stderr); return 2
    items.sort(key=lambda x: (x["source"], x["owner"], x["name"]))
    if args.baseline: compare_baseline(items, args.baseline)
    write_output(items, args.format, args.output)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
