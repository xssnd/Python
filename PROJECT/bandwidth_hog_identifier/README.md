# Bandwidth Hog Identifier per Process

Cross-platform best-effort network traffic attribution to process name and PID on Linux and Windows. Uses Scapy packet capture and correlates packet 5-tuples with the OS socket table exposed by psutil.

## Highlights

- Real-time per-process observed RX/TX traffic (combined byte rate; packet direction is not separately classified).
- PID, process name, observed bytes, interval rate, sortable top-process view.
- Linux and Windows support; interface selection and interface listing.
- Optional threshold alerts in Mbps.
- CSV and JSON Lines append-only export, stdout JSONL mode.
- Adjustable sampling interval, runtime duration, top-N display.
- Diagnostic logging, verbose mode, graceful Ctrl+C.
- Payload-blind packet length/endpoint observation only; no payload decoding.
- Process attribution refreshes periodically and falls back to **Unattributed / socket not found** when no mapping exists.
- Read-only operation: no firewall, routes, services, or system configuration changes.

## Accuracy / limitations

This is an observation-based estimator, not authoritative per-process accounting. Attribution can miss short-lived connections, UDP traffic, socket-table races, encrypted VPN/tunnel flows, NAT, and sockets owned by other users. A packet may be attributed to the wrong PID when socket tuple matches ambiguously. Captured byte counts include packet lengths and are not identical to application payload or interface counters. Interface traffic may overlap when capturing on virtual and physical interfaces.

Capture privileges are required (root/capabilities on Linux; Administrator/Npcap-compatible capture permissions on Windows). Only capture on systems and networks you are authorized to monitor. If Scapy or capture drivers are unavailable, the program exits with installation guidance.

## Requirements

- Python 3.10+
- psutil 5.9+
- Scapy 2.5+
- Rich 13.7+ (optional dashboard formatting)

## Install

```bash
python -m venv .venv
# Linux
source .venv/bin/activate
# Windows PowerShell
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Windows capture requires a compatible Npcap installation. Run PowerShell as Administrator for best visibility. Linux: run with sudo if packet capture/socket inspection permissions require it.

## Examples

```bash
# List interfaces
python monitor.py --list-interfaces

# Live capture (Linux)
sudo python monitor.py --interface eth0

# Windows PowerShell (elevated)
python monitor.py --interface "Ethernet"

# Alert when any attributed process exceeds 25 Mbps
sudo python monitor.py --interface eth0 --threshold-mbps 25

# Top 5 refresh every 0.5 sec, for 90 seconds
sudo python monitor.py --interface eth0 --interval 0.5 --duration 90 --top 5

# JSONL stream
sudo python monitor.py --interface eth0 --json

# Export appended samples
sudo python monitor.py --interface eth0 --export reports/bandwidth.csv --format csv
sudo python monitor.py --interface eth0 --export reports/traffic.jsonl --format jsonl
```

## CLI options

| Option | Description |
|---|---|
| `-i, --interface` | Capture interface; default Scapy-selected interface |
| `--list-interfaces` | List available interfaces and exit |
| `--interval` | Dashboard/sample interval in seconds |
| `--duration` | Optional runtime in seconds |
| `--threshold-mbps` | Alert threshold per attributed process |
| `--top` | Number of processes shown in dashboard |
| `--json` | JSON Lines to stdout |
| `--export` | Append samples to file |
| `--format` | CSV or JSONL export |
| `--log-file` | Optional log destination |
| `--verbose` | Debug logging |

## Troubleshooting

- **No process names:** socket enumeration or capture permissions may be insufficient; elevate privileges.
- **No packets:** verify interface name, adapter state, capture driver, and that the selected interface sees traffic.
- **Unattributed rows:** the OS socket table may not contain the flow or the connection may have closed before mapping.
- **High CPU:** increase `--interval`; packet capture itself remains live, but dashboard refresh is slower.
- **VPN/virtual networking:** capture on the appropriate adapter; tunnel traffic may not map to the originating application.

## Project structure

```text
bandwidth_hog_identifier/
├── monitor.py
├── requirements.txt
└── README.md
```
