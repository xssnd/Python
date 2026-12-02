# Scheduled Task & Cron Job Inventory

Read-only inventory and security review for Linux cron, systemd timers, and Windows Task Scheduler.

## Requirements
- Python 3.9+
- Linux: systemd utilities and cron utilities where installed; elevated privileges may be required to enumerate other users' crontabs.
- Windows: Windows PowerShell with the ScheduledTasks module. Run elevated for a more complete inventory.
- No third-party Python packages.

## Usage
```bash
python3 scheduled_task_cron_inventory.py
python3 scheduled_task_cron_inventory.py --format json --output inventory.json
python3 scheduled_task_cron_inventory.py --format csv --output inventory.csv
python3 scheduled_task_cron_inventory.py --baseline previous-inventory.json
```

On Windows:
```powershell
py .\scheduled_task_cron_inventory.py --format json --output inventory.json
```

## Notes
- Inventory is read-only; it does not run task actions or modify schedules.
- Access restrictions can cause incomplete results. Run with appropriate audit permissions.
- Heuristic risk flags are indicators for manual review, not proof of malicious activity.
- Baseline comparison expects a prior JSON inventory report.
