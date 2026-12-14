# Centralized Syslog Receiver & Forwarder

A lightweight, cross-platform Python syslog collector for network devices and servers. It accepts UDP and TCP syslog messages, parses common RFC 3164/RFC 5424 headers, normalizes events into JSON, stores them as JSON Lines, and optionally forwards them to another logging endpoint.

## Features
- **Cross-platform:** one script for Linux, Windows, and macOS.
- **UDP and TCP listeners:** independently enabled with configurable bind address and ports.
- **Syslog parsing:** RFC 3164 and RFC 5424; unknown formats retain their original message.
- **Normalized JSON:** timestamps, sender IP/port, hostname, application, process ID, message ID, facility, severity, structured data, and raw message.
- **Buffered ingestion:** bounded queue separates network handlers from disk writes; queue overflow is counted.
- **Persistent storage:** daily JSONL files, size-based splitting, and configurable retention cleanup.
- **Forwarding:** optional TCP, UDP, or TLS output; TLS certificate verification is enabled by default.
- **Source filtering:** optional IPv4/IPv6 CIDR allowlist.
- **Operational metrics:** received, stored, rejected, oversized, dropped, forwarded, and forwarding errors.
- **No third-party dependencies:** Python 3.9+ standard library only.

> Security: classic syslog over UDP/TCP is unauthenticated and may be spoofed or intercepted. Keep listeners on a trusted management network, restrict source CIDRs and firewall rules, and use TLS forwarding where supported. Do not expose port 514 publicly. TLS is for outbound forwarding; inbound TLS syslog is not implemented.

## Requirements
- Python 3.9 or newer.
- Network access from sending devices to the collector.
- Root/administrator privileges may be required for ports below 1024. Prefer port 5514 for initial deployment.

No pip installation is required.

## Quick start
~~~bash
python syslog_receiver.py --help
python syslog_receiver.py --check-config --config config.example.json
python syslog_receiver.py --config config.example.json
~~~

The example listens on UDP/TCP port 5514. Configure network devices to send syslog to the collector address and port.

Override settings without editing the config:
~~~bash
python syslog_receiver.py --host 192.168.10.20 --udp-port 5514 --tcp-port 5514 --output-dir ./logs
~~~

## Configuration
Copy config.example.json to config.json and customize it.

| Setting | Description |
|---|---|
| host | Interface address to bind; 0.0.0.0 listens on all IPv4 interfaces. |
| udp_port, tcp_port | Listener ports (1–65535). |
| enable_udp, enable_tcp | Enable each transport independently. |
| output_dir | Directory for JSONL files. |
| queue_size | Maximum pending events before new events are dropped. |
| max_message_bytes | Maximum accepted message size. |
| allowed_sources | Optional source CIDRs; empty means all sources. |
| retention_days | Delete collector JSONL files older than this many days; 0 disables cleanup. |
| max_file_mb | Split the daily file after this size. |
| forward.enabled | Enable outbound forwarding. |
| forward.protocol | tcp, udp, or tls. |
| forward.tls_verify | Verify remote TLS certificate and hostname; keep enabled. |

Example allowlist:
~~~json
"allowed_sources": ["192.168.10.0/24", "10.20.0.15/32", "2001:db8:10::/64"]
~~~

## JSON event example
~~~json
{"timestamp":"2026-12-14T10:00:00+00:00","received_at":"2026-12-14T10:00:01+00:00","source_ip":"192.168.10.1","source_port":55123,"hostname":"edge-router","app_name":"sshd","procid":"1234","facility":"auth","facility_code":4,"severity":"warning","severity_code":4,"format":"rfc5424","message":"authentication failure","structured_data":"-","raw":"<...>"}
~~~

Files are written to logs/syslog-YYYY-MM-DD.jsonl; additional files are numbered when the size threshold is reached.

## Testing
Run standard-library tests:
~~~bash
python -m unittest discover -s tests -v
python syslog_receiver.py --check-config --config config.example.json
~~~

Send a UDP test message:
~~~bash
python -c "import socket; s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM); s.sendto(b'<34>1 2026-12-14T10:00:00Z test-host test-app 123 ID47 - hello syslog',('127.0.0.1',5514))"
~~~

Send a newline-terminated TCP test message:
~~~bash
python -c "import socket; s=socket.create_connection(('127.0.0.1',5514)); s.sendall(b'<13>Dec 14 10:00:00 test-host sshd: login accepted\\n'); s.close()"
~~~

## Production deployment checklist
1. Use a dedicated service account and protected log directory.
2. Bind only to the management interface where possible.
3. Apply host/network firewall rules and configure allowed_sources.
4. Monitor queue drops, disk capacity, and forwarding errors.
5. Size retention and storage for expected event volume.
6. Use TLS forwarding with certificate verification on untrusted networks.
7. Configure systemd, Windows Task Scheduler/service wrapper, or launchd for automatic startup and restart.

## Limitations
- This is a lightweight collector, not a full SIEM, durable message broker, or HA cluster.
- UDP can lose packets; TCP input expects newline-delimited messages.
- Inbound TLS, RELP, compression, authentication, and vendor-specific enrichment are not included.
- Forwarding opens one connection per event; very high-volume deployments should use a persistent transport or message broker.
- Treat log content as untrusted input and protect stored logs and downstream consumers.
