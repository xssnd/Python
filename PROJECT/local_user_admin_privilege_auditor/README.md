# Local User & Admin Privilege Escalation Auditor

OS-specific, read-only tools comparing privileged local-group membership with an approved JSON baseline.

## Choose your script
- **Linux:** `auditor_linux.py` — audits `sudo` and `wheel` by default, including users with matching primary GIDs.
- **Windows:** `auditor_windows.py` — audits local `Administrators` membership through PowerShell LocalAccounts.

Each script refuses to run on the other OS. Python 3.9+ and standard library only; Windows requires PowerShell LocalAccounts.

## Usage
```bash
# Linux
python3 auditor_linux.py --init-baseline
python3 auditor_linux.py
python3 auditor_linux.py --json
python3 auditor_linux.py --groups sudo wheel docker

# Windows PowerShell
python auditor_windows.py --init-baseline
python auditor_windows.py
python auditor_windows.py --json
python auditor_windows.py --groups Administrators
```
Review and approve a newly captured baseline. Existing baselines are protected; use `--force` only for intentional reapproval. Options include `--baseline PATH`, `--reports DIR`, `--groups`, `--json`, and `--quiet`.

New privileged members are **HIGH** severity (exit code `2`); removals are **INFO**. Exit code `0` means compliant or baseline created; `1` means execution/configuration error. Timestamped JSON and CSV reports are written to `reports/` by default.

## Daily scheduling
Linux cron example:
```cron
0 2 * * * /usr/bin/python3 /opt/admin-privilege-auditor/auditor_linux.py --baseline /etc/admin-privilege-auditor/approved_baseline.json --reports /var/log/admin-privilege-auditor >> /var/log/admin-privilege-auditor-cron.log 2>&1
```
Windows Task Scheduler: run `python.exe` daily with arguments:
```text
"C:\\AdminPrivilegeAuditor\\auditor_windows.py" --baseline "C:\\AdminPrivilegeAuditor\\approved_baseline.json" --reports "C:\\AdminPrivilegeAuditor\\reports"
```
Configure the task's working directory and permissions.

## Security notes
- Protect baselines and reports; forward findings to central tamper-resistant logging where possible.
- Baselines are host-specific; do not copy between machines without approval.
- Windows direct group members are listed; nested domain groups are not recursively expanded.
- Linux uses NSS via `getent`; validate behavior with your identity provider.
- Both scripts are read-only and do not modify accounts, groups, or privileges.
