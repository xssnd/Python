# Local User & Admin Privilege Escalation Auditor

Read-only, cross-platform utility that snapshots privileged local group memberships and compares them against an approved JSON baseline.

## Features
- Linux: audits `sudo` and `wheel`, including accounts with matching primary GIDs.
- Windows: audits local `Administrators` membership using PowerShell LocalAccounts.
- Baseline initialization with overwrite protection (`--force` required to replace).
- Newly added privileged accounts are **HIGH** severity; removals are **INFO**.
- Host identity, timestamp, baseline metadata; timestamped JSON and CSV reports.
- Automation exit codes: `0` compliant/baseline created, `2` drift detected, `1` runtime/configuration error.
- Custom group list, output paths, JSON output, and quiet mode.
- Read-only; no users, groups, or privileges are modified.

## Requirements
- Python 3.9+ (standard library only).
- Linux: `getent` (NSS).
- Windows: PowerShell and LocalAccounts module; adequate permissions to enumerate group membership.

## Usage
Initialize the current state as the baseline (then review/approve and secure it):
```bash
python3 auditor.py --init-baseline
```
Compare against the saved baseline:
```bash
python3 auditor.py
python3 auditor.py --json
python3 auditor.py --baseline /secure/approved.json --reports /var/log/admin-audit
```
Custom groups (Linux example):
```bash
python3 auditor.py --groups sudo wheel docker
```
Replace the baseline only after formal approval:
```bash
python3 auditor.py --init-baseline --force
```
Reports are written to `reports/` by default. Keep baselines and reports access-controlled and preferably forward results to a central tamper-resistant system.

## Daily scheduling
Linux cron example, adjust paths and permissions:
```cron
0 2 * * * /usr/bin/python3 /opt/admin-privilege-auditor/auditor.py --baseline /etc/admin-privilege-auditor/approved_baseline.json --reports /var/log/admin-privilege-auditor >> /var/log/admin-privilege-auditor-cron.log 2>&1
```
Windows Task Scheduler: schedule a daily task (for example 02:00), program `python.exe`, arguments `"C:\\AdminPrivilegeAuditor\\auditor.py" --baseline "C:\\AdminPrivilegeAuditor\\approved_baseline.json" --reports "C:\\AdminPrivilegeAuditor\\reports"`. Configure the task's working directory and ensure it can read groups and write reports.

## Caveats
- Windows direct group members are collected; nested domain groups are shown as group entries and are not expanded recursively.
- Linux group resolution uses NSS/getent; validate behavior for your identity provider.
- Host baselines should not be copied across systems without intentional review.
