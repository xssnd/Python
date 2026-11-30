#!/usr/bin/env python3
"""Read-only local privileged-group baseline auditor for Linux and Windows."""
from __future__ import annotations
import argparse, csv, json, os, platform, socket, subprocess, sys
from datetime import datetime, timezone
from pathlib import Path

BASELINE_DEFAULT = Path(__file__).with_name("approved_baseline.json")
REPORTS_DEFAULT = Path(__file__).with_name("reports")
LINUX_GROUPS = ["sudo", "wheel"]
WINDOWS_GROUPS = ["Administrators"]

def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

def cmd(args, timeout=20):
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)

def linux_members(groups):
    result = {}
    passwd = cmd(["getent", "passwd"])
    if passwd.returncode:
        raise RuntimeError("getent passwd failed")
    passwd_rows = [line.split(":") for line in passwd.stdout.splitlines()]
    for group in groups:
        cp = cmd(["getent", "group", group])
        members = set()
        if cp.returncode == 0 and cp.stdout.strip():
            parts = cp.stdout.strip().split(":")
            gid = parts[2] if len(parts) > 2 else ""
            members.update(x.strip() for x in (parts[3].split(",") if len(parts) > 3 else []) if x.strip())
            if gid:
                members.update(row[0] for row in passwd_rows if len(row) > 3 and row[3] == gid)
        result[group] = sorted(members, key=str.casefold)
    return result

def windows_members(groups):
    result = {}
    for group in groups:
        ps = ("$ErrorActionPreference='Stop'; "
              f"$g=Get-LocalGroup -Name {json.dumps(group)}; "
              "$m=Get-LocalGroupMember -Group $g.Name | Select-Object Name,ObjectClass,PrincipalSource; "
              "$m | ConvertTo-Json -Compress")
        cp = cmd(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps])
        if cp.returncode:
            raise RuntimeError(f"PowerShell group query failed for {group}: {cp.stderr.strip()}")
        raw = cp.stdout.strip()
        members = json.loads(raw) if raw else []
        if members is None:
            members = []
        if isinstance(members, dict):
            members = [members]
        result[group] = sorted({str(m.get("Name", "")).strip() for m in members if m.get("Name")}, key=str.casefold)
    return result

def collect(groups=None):
    os_name = "Windows" if os.name == "nt" else "Linux" if sys.platform.startswith("linux") else platform.system()
    selected = groups or (LINUX_GROUPS if os_name == "Linux" else WINDOWS_GROUPS if os_name == "Windows" else [])
    if not selected:
        raise RuntimeError(f"Unsupported OS: {os_name}")
    members = linux_members(selected) if os_name == "Linux" else windows_members(selected)
    return {"schema_version": 1, "host": socket.getfqdn() or socket.gethostname(),
            "os": os_name, "captured_at": now(), "groups": members}

def atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(temp, path)

def initialize_baseline(path, current, force=False):
    if path.exists() and not force:
        raise RuntimeError(f"Baseline already exists at {path}; use --force only for intentional reapproval.")
    baseline = {"schema_version": 1, "approved_at": now(),
        "approved_by": os.getenv("USER") or os.getenv("USERNAME") or "unknown",
        "host": current["host"], "os": current["os"], "groups": current["groups"]}
    atomic_write(path, baseline)

def load_baseline(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise RuntimeError(f"No baseline found at {path}. Run --init-baseline first.")
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Baseline JSON is invalid: {exc}")
    if not isinstance(data.get("groups"), dict):
        raise RuntimeError("Baseline is missing a groups object.")
    return data

def compare(baseline, current):
    changes = []
    for group in sorted(set(baseline["groups"]) | set(current["groups"]), key=str.casefold):
        old = set(baseline["groups"].get(group, []))
        new = set(current["groups"].get(group, []))
        for account in sorted(new - old, key=str.casefold):
            changes.append({"change": "ADDED_PRIVILEGED_MEMBER", "group": group, "account": account, "severity": "HIGH"})
        for account in sorted(old - new, key=str.casefold):
            changes.append({"change": "REMOVED_PRIVILEGED_MEMBER", "group": group, "account": account, "severity": "INFO"})
    drift = any(x["severity"] == "HIGH" for x in changes)
    return {"host": current["host"], "os": current["os"], "checked_at": current["captured_at"],
            "baseline_host": baseline.get("host"), "baseline_approved_at": baseline.get("approved_at"),
            "status": "DRIFT" if drift else "COMPLIANT", "changes": changes}

def export(report, folder):
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    safehost = "".join(c if c.isalnum() or c in "._-" else "_" for c in report["host"])
    out = folder / f"privilege_audit_{safehost}_{stamp}.json"
    atomic_write(out, report)
    with out.with_suffix(".csv").open("w", newline="", encoding="utf-8") as fh:
        fields = ["host", "checked_at", "status", "change", "severity", "group", "account"]
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        if report["changes"]:
            for item in report["changes"]:
                writer.writerow({"host": report["host"], "checked_at": report["checked_at"], "status": report["status"], **item})
        else:
            writer.writerow({"host": report["host"], "checked_at": report["checked_at"], "status": report["status"], "change": "NO_DRIFT", "severity": "INFO"})
    return out

def main():
    p = argparse.ArgumentParser(description="Compare local admin-group memberships with an approved baseline (read-only).")
    p.add_argument("--baseline", type=Path, default=BASELINE_DEFAULT, help="Baseline JSON file")
    p.add_argument("--reports", type=Path, default=REPORTS_DEFAULT, help="Output directory for JSON/CSV reports")
    p.add_argument("--groups", nargs="+", help="Groups to audit (Linux sudo/wheel; Windows Administrators)")
    p.add_argument("--init-baseline", action="store_true", help="Capture current memberships as a baseline")
    p.add_argument("--force", action="store_true", help="Overwrite baseline during initialization")
    p.add_argument("--json", action="store_true", help="Print report JSON to stdout")
    p.add_argument("--quiet", action="store_true", help="Suppress console summary")
    args = p.parse_args()
    try:
        current = collect(args.groups)
        if args.init_baseline:
            initialize_baseline(args.baseline, current, args.force)
            print(f"Baseline saved: {args.baseline}. Review and approve it before scheduled auditing.")
            return 0
        baseline = load_baseline(args.baseline)
        report = compare(baseline, current)
        path = export(report, args.reports)
        if args.json:
            print(json.dumps(report, indent=2))
        elif not args.quiet:
            print(f"\nAdmin Membership Audit: {report['host']} ({report['os']})")
            print(f"Result: {report['status']} | {report['checked_at']}")
            print("-" * 70)
            if not report["changes"]:
                print("No membership changes detected.")
            for change in report["changes"]:
                print(f"[{change['severity']}] {change['change']}: {change['account']} -> {change['group']}")
            print(f"JSON: {path}\nCSV : {path.with_suffix('.csv')}")
        return 2 if report["status"] == "DRIFT" else 0
    except (OSError, subprocess.TimeoutExpired, RuntimeError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

if __name__ == "__main__":
    sys.exit(main())
