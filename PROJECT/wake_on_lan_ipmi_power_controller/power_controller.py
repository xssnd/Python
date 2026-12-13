#!/usr/bin/env python3
"""Cross-platform Wake-on-LAN, IPMI and Redfish server power controller."""
from __future__ import annotations
import argparse, base64, getpass, ipaddress, json, logging, os, re, socket, ssl, subprocess, sys, time
import urllib.error, urllib.parse, urllib.request
from pathlib import Path
LOG = logging.getLogger("power_controller")
VERSION = "1.0.0"

class ControllerError(RuntimeError):
    pass

def normalize_mac(value: str) -> str:
    compact = re.sub(r"[:-]", "", value.strip())
    if not re.fullmatch(r"[0-9a-fA-F]{12}", compact):
        raise ValueError(f"Invalid MAC address: {value!r}")
    return ":".join(compact[i:i+2].lower() for i in range(0, 12, 2))

def build_magic_packet(mac: str) -> bytes:
    return b"\xff" * 6 + bytes.fromhex(normalize_mac(mac).replace(":", "")) * 16

def send_wol(mac: str, broadcast: str, port: int, repeat: int, interval: float) -> None:
    ip = ipaddress.ip_address(broadcast)
    if not 1 <= port <= 65535 or not 1 <= repeat <= 20 or not 0 <= interval <= 10:
        raise ValueError("Invalid WoL port/repeat/interval.")
    family = socket.AF_INET6 if ip.version == 6 else socket.AF_INET
    with socket.socket(family, socket.SOCK_DGRAM) as sock:
        if family == socket.AF_INET:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        dest = (broadcast, port, 0, 0) if family == socket.AF_INET6 else (broadcast, port)
        packet = build_magic_packet(mac)
        for n in range(repeat):
            sock.sendto(packet, dest)
            if n + 1 < repeat:
                time.sleep(interval)

def load_config(path):
    if not path:
        return {"targets": {}}
    p = Path(path).expanduser()
    if p.stat().st_size > 1024 * 1024:
        raise ControllerError("Config exceeds 1 MiB.")
    data = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("targets", {}), dict):
        raise ControllerError("Config must contain a targets object.")
    return data

def target_config(config, name):
    item = config.get("targets", {}).get(name)
    if not isinstance(item, dict):
        raise ControllerError(f"Target {name!r} is missing from config.")
    return item

def run_ipmi(item, action, interface, timeout, dry_run):
    if action not in {"status", "on", "off", "cycle", "reset"}:
        raise ValueError("Invalid IPMI action.")
    host, user = item.get("ipmi_host"), item.get("ipmi_user")
    if not host or not user:
        raise ControllerError("ipmi_host and ipmi_user are required.")
    cmd = ["ipmitool", "-I", interface, "-H", str(host), "-U", str(user)]
    cmd += ["power", "status" if action == "status" else action]
    if dry_run:
        print("DRY RUN:", " ".join(cmd))
        return
    password = os.environ.get("IPMI_PASSWORD")
    if password is None:
        password = getpass.getpass("IPMI password (hidden): ")
    env = os.environ.copy()
    env["IPMI_PASSWORD"] = password
    cmd.insert(1, "-E")
    try:
        result = subprocess.run(cmd, env=env, capture_output=True, text=True,
                                timeout=timeout, check=False, shell=False)
    except FileNotFoundError as exc:
        raise ControllerError("ipmitool not found; install it and add it to PATH.") from exc
    except subprocess.TimeoutExpired as exc:
        raise ControllerError(f"IPMI timed out after {timeout}s.") from exc
    if result.returncode:
        raise ControllerError(f"ipmitool failed ({result.returncode}): {(result.stderr or result.stdout).strip()[:400]}")
    print(result.stdout.strip() or "IPMI command completed.")

class Redfish:
    def __init__(self, url, user, password, verify, timeout):
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
            raise ControllerError("Redfish endpoint must be HTTPS without embedded credentials.")
        self.base, self.user, self.password, self.timeout = url.rstrip("/"), user, password, timeout
        self.context = ssl.create_default_context() if verify else ssl._create_unverified_context()

    def request(self, path, method="GET", payload=None):
        if not path.startswith("/") or path.startswith("//"):
            raise ControllerError("Invalid Redfish resource URI.")
        headers = {"Authorization": "Basic " + base64.b64encode(
            f"{self.user}:{self.password}".encode()).decode(), "Accept": "application/json"}
        body = json.dumps(payload).encode() if payload is not None else None
        if body is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout, context=self.context) as response:
                raw = response.read(2 * 1024 * 1024 + 1)
                if len(raw) > 2 * 1024 * 1024:
                    raise ControllerError("Redfish response exceeds 2 MiB.")
                return json.loads(raw) if raw.strip() else {}
        except urllib.error.HTTPError as exc:
            detail = exc.read(1024).decode("utf-8", "replace")
            raise ControllerError(f"Redfish HTTP {exc.code}: {detail[:300]}") from exc
        except (urllib.error.URLError, TimeoutError, ssl.SSLError, json.JSONDecodeError) as exc:
            raise ControllerError(f"Redfish request failed: {exc}") from exc

    def power(self, action, system_id, dry_run):
        reset = {"on":"On", "off":"GracefulShutdown", "force-off":"ForceOff",
                 "cycle":"PowerCycle", "reset":"ForceRestart", "graceful-restart":"GracefulRestart"}
        if action not in reset:
            raise ValueError("Invalid Redfish action.")
        systems = self.request("/redfish/v1/Systems").get("Members", [])
        if system_id:
            member = next((m for m in systems if m.get("@odata.id", "").rstrip("/").split("/")[-1] == system_id), None)
        elif len(systems) == 1:
            member = systems[0]
        else:
            raise ControllerError("Specify --system-id when BMC has zero or multiple systems.")
        if not member or not str(member.get("@odata.id", "")).startswith("/"):
            raise ControllerError("Redfish system member not found or invalid.")
        uri = member["@odata.id"]
        system = self.request(uri)
        action_info = system.get("Actions", {}).get("#ComputerSystem.Reset", {})
        endpoint = action_info.get("target") or uri.rstrip("/") + "/Actions/ComputerSystem.Reset"
        if not endpoint.startswith("/"):
            raise ControllerError("Invalid Redfish reset action URI.")
        payload = {"ResetType": reset[action]}
        if dry_run:
            print(json.dumps({"dry_run":True,"endpoint":endpoint,"payload":payload}, indent=2))
            return
        self.request(endpoint, "POST", payload)
        print(f"Redfish {reset[action]} request submitted for {uri}.")

def build_parser():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    p.add_argument("--config", help="JSON target inventory")
    p.add_argument("--timeout", type=int, default=15)
    p.add_argument("--verbose", action="store_true")
    p.add_argument("--version", action="version", version=f"Power Controller {VERSION}")
    sub = p.add_subparsers(dest="mode", required=True)
    w = sub.add_parser("wol", help="send a Wake-on-LAN magic packet")
    w.add_argument("--target"); w.add_argument("--mac")
    w.add_argument("--broadcast"); w.add_argument("--port", type=int)
    w.add_argument("--repeat", type=int, default=3); w.add_argument("--interval", type=float, default=.2)
    i = sub.add_parser("ipmi", help="use ipmitool")
    i.add_argument("--target", required=True); i.add_argument("--action", choices=["status","on","off","cycle","reset"], required=True)
    i.add_argument("--interface", choices=["lanplus","lan"], default="lanplus")
    i.add_argument("--yes", action="store_true"); i.add_argument("--dry-run", action="store_true")
    r = sub.add_parser("redfish", help="use Redfish over HTTPS")
    r.add_argument("--target", required=True)
    r.add_argument("--action", choices=["on","off","force-off","cycle","reset","graceful-restart"], required=True)
    r.add_argument("--system-id"); r.add_argument("--insecure", action="store_true")
    r.add_argument("--yes", action="store_true"); r.add_argument("--dry-run", action="store_true")
    return p

def main(argv=None):
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(levelname)s: %(message)s")
    try:
        if not 1 <= args.timeout <= 300:
            raise ValueError("--timeout must be between 1 and 300.")
        config = load_config(args.config)
        if args.mode == "wol":
            item = target_config(config, args.target) if args.target else {}
            mac = args.mac or item.get("mac")
            if not mac:
                raise ControllerError("Provide --mac or configure mac for --target.")
            send_wol(mac, args.broadcast or item.get("broadcast", "255.255.255.255"),
                     args.port or int(item.get("wol_port", 9)), args.repeat, args.interval)
            print(f"Magic packet sent to {normalize_mac(mac)} (send success does not confirm boot).")
            return 0
        item = target_config(config, args.target)
        if args.mode == "ipmi":
            if args.action != "status" and not (args.yes or args.dry_run):
                raise ControllerError("State-changing IPMI action requires --yes (or --dry-run).")
            run_ipmi(item, args.action, args.interface, args.timeout, args.dry_run)
            return 0
        if args.action != "on" and not (args.yes or args.dry_run):
            raise ControllerError("Redfish power action requires --yes (or --dry-run).")
        password = os.environ.get("REDFISH_PASSWORD")
        if password is None:
            if args.dry_run:
                password = "dry-run-placeholder"
            else:
                password = getpass.getpass("Redfish password (hidden): ")
        client = Redfish(str(item.get("redfish_url","")), str(item.get("redfish_user","")),
                         password, not args.insecure, args.timeout)
        client.power(args.action, args.system_id or item.get("system_id"), args.dry_run)
        return 0
    except (ControllerError, ValueError, OSError, KeyError, TypeError) as exc:
        LOG.error("%s", exc)
        return 2

if __name__ == "__main__":
    sys.exit(main())
