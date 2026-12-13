# Automated Post-Reboot Sanity Checker

A single-file, cross-platform Python utility that validates critical infrastructure after startup:

- Configurable mount points (Linux mount-point verification; Windows drive/path accessibility).
- Linux systemd services and Windows Services status.
- TCP reachability for local or remote application/database endpoints.
- Startup grace period and bounded retries for slow boot sequences.
- Human-readable, JSON, and CSV reports.
- Optional generic JSON webhook notification.
- Non-zero exit codes for failed checks, suitable for monitoring and automation.

## Requirements

- Python 3.9+ (standard library only).
- Linux: `systemd` for service-state checks.
- Windows: PowerShell for Windows Service checks.
- Run with an account that can inspect the configured paths and services. Elevated privileges are generally not required for these read-only checks.

## Installation

Copy this directory to a stable location, for example:

- Linux: `/opt/post-reboot-sanity-checker/`
- Windows: `C:\ProgramData\PostRebootSanityChecker\`

Copy `config.example.json` to `config.json` and edit the mount paths, service names, and TCP endpoints for your environment.

Run manually:

```bash
python checker.py --config config.json --no-wait
python checker.py --config config.json --json
python checker.py --config config.json --csv report.csv
```

## Configuration

- `startup_grace_seconds`: wait after boot before checking.
- `retry_interval_seconds`: delay between retry rounds.
- `retry_attempts`: maximum full check rounds (1–20).
- `checks.mounts[].path`: mount point or Windows drive/path. On Linux it must be a real mount point, not merely an existing directory.
- `checks.mounts[].expected_source`: optional Linux source substring check.
- `checks.services[].name`: systemd unit name on Linux or Windows service name on Windows.
- `checks.ports[]`: TCP host and port to test. Use 127.0.0.1 for local-only checks.
- `notifications.webhook_url`: optional HTTPS endpoint accepting a JSON POST. Protect the endpoint and avoid embedding secrets in the URL.

## Automatic execution at boot

### Linux (systemd)

Create `/etc/systemd/system/post-reboot-sanity-check.service`:

```ini
[Unit]
Description=Post-reboot infrastructure sanity checks
Wants=network-online.target
After=local-fs.target network-online.target

[Service]
Type=oneshot
ExecStart=/usr/bin/python3 /opt/post-reboot-sanity-checker/checker.py --config /opt/post-reboot-sanity-checker/config.json
User=root
Group=root

[Install]
WantedBy=multi-user.target
```

Enable it:

```bash
sudo systemctl daemon-reload
sudo systemctl enable post-reboot-sanity-check.service
sudo systemctl start post-reboot-sanity-check.service
sudo systemctl status post-reboot-sanity-check.service
journalctl -u post-reboot-sanity-check.service -b
```

Use a dedicated least-privilege account where possible; root is not required for ordinary checks. Add explicit systemd dependencies for mounts/services that must be ready before the checker runs. The built-in grace period and retries are a fallback, not a replacement for correct unit ordering.

### Windows (Task Scheduler)

Run PowerShell as Administrator to register a startup task (adjust paths/account):

```powershell
$python = (Get-Command python.exe).Source
$script = 'C:\ProgramData\PostRebootSanityChecker\checker.py'
$config = 'C:\ProgramData\PostRebootSanityChecker\config.json'
$action = New-ScheduledTaskAction -Execute $python -Argument "--config `"$config`""
$trigger = New-ScheduledTaskTrigger -AtStartup
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 5)
Register-ScheduledTask -TaskName 'Post-Reboot Sanity Checker' -Action $action -Trigger $trigger -Settings $settings -RunLevel Highest -Description 'Checks critical mounts, services and TCP ports after boot.'
```

Review results in Task Scheduler history or configure a webhook. Task Scheduler's Last Run Result reflects the script exit code.

## Exit codes

- `0`: all configured checks passed (SKIP checks do not fail the run).
- `1`: one or more checks failed.
- `2`: configuration or report-output error.

## Operational notes

- The checker is intentionally read-only: it does not mount volumes, restart services, or modify firewall rules.
- TCP checks verify connection establishment only; they do not validate HTTP responses, database authentication, SQL queries, or application correctness.
- For database readiness beyond an open port, add an application-specific health endpoint or authenticated query in a future integration.
- Windows mount checks verify drive/path accessibility; they do not validate remote share identity.
- Ensure the configured webhook is trusted and reachable. Reports may disclose internal hostnames and service names.
