# Cross-Platform Wake-on-LAN & IPMI Power Controller

A unified CLI for waking servers with WoL and controlling chassis power through IPMI or DMTF Redfish.

## Features
- Cross-platform WoL magic packet sender (IPv4 broadcast and IPv6 destination), repeat/interval and configurable UDP port.
- IPMI status/on/off/cycle/reset through ipmitool (lanplus or lan).
- Redfish discovery and power on, graceful shutdown, force off, cycle, reset and graceful restart.
- JSON inventory for multiple servers; separate MAC and BMC settings.
- Credentials via hidden prompt or environment variables; never stored in inventory or command arguments.
- Redfish TLS verification enabled by default; optional insecure mode for controlled troubleshooting.
- Confirmation guard (--yes) for disruptive operations; --dry-run preview for IPMI and Redfish.
- Input validation, bounded timeouts, clear dependency errors, no shell invocation.

## Compatibility
Python 3.9+ on Linux, Windows and macOS. WoL and Redfish use the standard library. IPMI requires ipmitool installed and available on PATH on the chosen OS. WoL send success does not guarantee the machine booted; NIC/firmware, VLAN and switch broadcast policy must support it.

## Install
```bash
git clone https://github.com/xssnd/Python.git
cd Python/PROJECT/wake_on_lan_ipmi_power_controller
python3 -m venv .venv
source .venv/bin/activate
```

Windows PowerShell:
```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
```

Install ipmitool only for IPMI: Debian/Ubuntu: sudo apt install ipmitool; RHEL-family: sudo dnf install ipmitool; macOS: brew install ipmitool. On Windows install a trusted build and add it to PATH. No pip dependencies.

## Configure
Copy config.example.json to config.json and edit target addresses and usernames. Do not put passwords in the file.

```json
{
  "targets": {
    "rack01": {
      "mac": "00:11:22:33:44:55",
      "broadcast": "192.168.10.255",
      "wol_port": 9,
      "ipmi_host": "192.168.10.20",
      "ipmi_user": "bmc-operator",
      "redfish_url": "https://192.168.10.20",
      "redfish_user": "bmc-operator",
      "system_id": "1"
    }
  }
}
```

## Usage
```bash
python power_controller.py wol --mac 00:11:22:33:44:55
python power_controller.py --config config.json wol --target rack01
python power_controller.py --config config.json ipmi --target rack01 --action status
export IPMI_PASSWORD='secret'
python power_controller.py --config config.json ipmi --target rack01 --action on --yes
export REDFISH_PASSWORD='secret'
python power_controller.py --config config.json redfish --target rack01 --action graceful-restart --yes
python power_controller.py --config config.json redfish --target rack01 --action force-off --dry-run
```

Power-changing IPMI/Redfish operations require --yes. Passwords can also be entered at a hidden interactive prompt. Redfish uses HTTPS Basic authentication; use a least-privilege BMC account and a trusted CA. Avoid --insecure in production.

## Security and operations
Use only on systems you are authorized to administer. Keep BMCs on a dedicated management network and never expose IPMI/Redfish publicly. Power-off, cycle and reset can interrupt workloads; confirm maintenance impact. WoL is best-effort UDP. Firmware vendors differ in Redfish reset action support.

## Troubleshooting
- WoL not waking: check MAC, directed broadcast, UDP port, NIC/BIOS WoL, switch and VLAN behavior.
- ipmitool missing: install it and verify ipmitool -V.
- IPMI authentication failure: check credentials, BMC LAN access and account privileges.
- Redfish 401/403: verify Redfish enablement and account role.
- TLS failure: trust the BMC CA rather than disabling verification.
- Multiple Redfish systems: specify system_id in inventory or --system-id.

## License
Use according to the repository license.
