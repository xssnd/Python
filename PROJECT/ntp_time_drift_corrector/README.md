# Automated NTP Time-Drift Corrector & Alerter

Cross-platform Python utility to measure local clock offset against multiple NTP servers, report drift, and optionally request a resynchronization from the operating system's time service. Designed to help prevent Kerberos/Active Directory authentication issues, TLS validation failures, log correlation problems, and scheduled-job anomalies.

## Features

- Query multiple NTP endpoints (UDP/123) and calculate clock offset and round-trip delay using NTP timestamps.
- Uses a median offset across valid samples to reduce the impact of one anomalous responder.
- Alert threshold in seconds; exit status is suitable for cron, monitoring agents, and CI.
- Built-in defaults plus custom servers, repeatable CLI options, and JSON configuration.
- Human-readable and JSON output, including raw samples, stratum, delay, timestamps, failures, host and platform.
- Optional generic webhook alert delivery (HTTP POST JSON) via configuration or environment variable.
- Optional OS time-service resync: Windows via `w32tm`, Linux via `timedatectl` and optional `chronyc makestep`, macOS via `sntp`.
- Re-measures after resync and includes post-resync sample data.
- Safe by default: measurement only; time changes require both `--correct` and `--apply`.
- No third-party Python dependencies.

## Requirements

- Python 3.9+
- Outbound UDP port 123 to the chosen NTP servers for checks
- Optional: time service tools (Windows `w32tm`; Linux `timedatectl`, `chronyc`; macOS `sntp`)
- Privileges may be required by the OS for time resynchronization
- For webhook alerts, outbound HTTPS access

NTP server availability and firewall policies vary. The defaults are public NTP services, not a guarantee of stratum-1 service on every query. For critical environments, configure organization-approved NTP servers and verify their upstream stratum and trust policy.

## Installation

No pip dependencies are required:

```bash
cd ntp_time_drift_corrector
chmod +x monitor.py
```

Copy the example configuration if needed:

```bash
cp config.example.json config.json
# Edit servers, threshold, and webhook_url
```

## Usage

Basic check:

```bash
python3 monitor.py
```

Specify endpoints and threshold (1 second default):

```bash
python3 monitor.py --server ntp1.example.net --server ntp2.example.net --threshold 0.250
```

JSON output for automation:

```bash
python3 monitor.py --json
```

Use config:

```bash
python3 monitor.py --config config.json
```

Request time-service resynchronization (explicit opt-in):

```bash
python3 monitor.py --correct --apply
```

`--correct` without `--apply` is rejected. This script does not directly set arbitrary clock values; it asks the platform time service to resynchronize. Linux may use chrony/systemd-timesyncd depending on host configuration. On Windows, run in an elevated terminal if required.

## Alerts and automation

Set `webhook_url` in the config or the `NTP_DRIFT_WEBHOOK_URL` environment variable. When drift exceeds the configured threshold or no measurements are available, the script posts a JSON payload. Protect webhook URLs as secrets; environment variables are preferred for sensitive endpoints.

Example cron entry (checks every 5 minutes; adjust path and environment):

```cron
*/5 * * * * /usr/bin/python3 /opt/ntp_time_drift_corrector/monitor.py --config /etc/ntp-drift/config.json --json >> /var/log/ntp-drift-monitor.log 2>&1
```

## Exit codes

- `0`: drift is within threshold.
- `1`: drift is above threshold or no usable measurements were received.
- `2`: invalid CLI/configuration.

## Important operational notes

- A single offset measurement is an estimate and can be affected by network asymmetry, jitter, server selection, and clock stepping.
- UDP/123 filtering or DNS problems may prevent measurement; failures are included in output.
- Offset uses local wall-clock timestamps and NTP server transmit/receive timestamps; this is a diagnostic measurement, not a replacement for a continuously running NTP client.
- Configure and maintain chrony, systemd-timesyncd, Windows Time, or your approved time-sync service for continuous synchronization. Use this tool for visibility and alerting.
- Do not point critical production systems at arbitrary public time sources; use the organization's approved hierarchy and verify server configuration.
- Resync can change timestamps and affect running workloads; review impact before enabling automated correction.

## License

Use under the repository's applicable license.
