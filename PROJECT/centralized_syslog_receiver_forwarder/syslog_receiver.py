#!/usr/bin/env python3
"""Cross-platform syslog receiver, normalizer, JSONL store, and forwarder."""
from __future__ import annotations
import argparse, ipaddress, json, logging, queue, re, socket, socketserver, ssl, sys, threading, time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

APP_NAME = "Centralized Syslog Receiver & Forwarder"
RFC5424 = re.compile(r"^<(?P<pri>\d{1,3})>1 (?P<ts>\S+) (?P<host>\S+) (?P<app>\S+) (?P<proc>\S+) (?P<msgid>\S+) (?P<sd>(?:\[[^\]]*\]|-)+) ?(?P<msg>.*)$")
RFC3164 = re.compile(r"^<(?P<pri>\d{1,3})>(?P<ts>[A-Z][a-z]{2}\s+\d{1,2}\s+\d\d:\d\d:\d\d)\s+(?P<host>\S+)\s+(?P<msg>.*)$")
FACILITIES = ["kern", "user", "mail", "daemon", "auth", "syslog", "lpr", "news", "uucp", "clock", "authpriv", "ftp", "ntp", "audit", "alert", "clock2", "local0", "local1", "local2", "local3", "local4", "local5", "local6", "local7"]
SEVERITIES = ["emergency", "alert", "critical", "error", "warning", "notice", "informational", "debug"]
DEFAULTS = {"host":"0.0.0.0","udp_port":5514,"tcp_port":5514,"enable_udp":True,"enable_tcp":True,"output_dir":"logs","queue_size":10000,"max_message_bytes":65535,"allowed_sources":[],"retention_days":30,"max_file_mb":100,"forward":{"enabled":False,"host":"","port":514,"protocol":"tcp","timeout":3,"tls_verify":True}}

def parse_syslog(raw: str, source_ip: str, source_port: int) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    event = {"timestamp":now.isoformat(),"received_at":now.isoformat(),"source_ip":source_ip,"source_port":source_port,"hostname":None,"app_name":None,"procid":None,"msgid":None,"facility":None,"facility_code":None,"severity":None,"severity_code":None,"format":"unknown","message":raw,"structured_data":None,"raw":raw}
    match = RFC5424.match(raw)
    if match:
        g = match.groupdict(); event["format"] = "rfc5424"
        event.update(hostname=None if g["host"]=="-" else g["host"],app_name=None if g["app"]=="-" else g["app"],procid=None if g["proc"]=="-" else g["proc"],msgid=None if g["msgid"]=="-" else g["msgid"],structured_data=None if g["sd"]=="-" else g["sd"],message=g["msg"])
        try: event["timestamp"] = datetime.fromisoformat(g["ts"].replace("Z","+00:00")).astimezone(timezone.utc).isoformat()
        except ValueError: pass
        pri = int(g["pri"])
    else:
        match = RFC3164.match(raw)
        if match:
            g = match.groupdict(); event["format"] = "rfc3164"
            event.update(hostname=g["host"],message=g["msg"])
            try:
                parsed = datetime.strptime(f"{now.year} {g['ts']}","%Y %b %d %H:%M:%S").replace(tzinfo=timezone.utc)
                if parsed > now: parsed = parsed.replace(year=now.year-1)
                event["timestamp"] = parsed.isoformat()
            except ValueError: pass
            pri = int(g["pri"])
        else:
            found = re.match(r"^<(\d{1,3})>",raw); pri = int(found.group(1)) if found else -1
    if 0 <= pri <= 191:
        facility,severity = divmod(pri,8)
        event.update(facility_code=facility,facility=FACILITIES[facility],severity_code=severity,severity=SEVERITIES[severity])
    return event

class SourcePolicy:
    def __init__(self, networks: list[str]):
        try: self.networks = [ipaddress.ip_network(item,strict=False) for item in networks]
        except ValueError as exc: raise ValueError(f"Invalid allowed_sources CIDR: {exc}") from exc
    def permits(self,address: str) -> bool:
        if not self.networks: return True
        try:
            ip = ipaddress.ip_address(address.split("%",1)[0])
            return any(ip in network for network in self.networks)
        except ValueError: return False

class JsonlStore:
    def __init__(self,directory: str,max_file_mb: int,retention_days: int):
        self.directory=Path(directory); self.directory.mkdir(parents=True,exist_ok=True)
        self.max_bytes=max(1,max_file_mb)*1024*1024; self.retention_days=max(0,retention_days); self.lock=threading.Lock()
    def write(self,event: dict[str,Any]) -> None:
        day=datetime.now(timezone.utc).strftime("%Y-%m-%d")
        with self.lock:
            path=self.directory/f"syslog-{day}.jsonl"
            if path.exists() and path.stat().st_size >= self.max_bytes:
                index=1
                while (self.directory/f"syslog-{day}.{index}.jsonl").exists(): index+=1
                path=self.directory/f"syslog-{day}.{index}.jsonl"
            with path.open("a",encoding="utf-8") as stream: stream.write(json.dumps(event,ensure_ascii=False,separators=(",",":"))+"\n")
    def cleanup(self) -> int:
        if not self.retention_days: return 0
        cutoff=time.time()-self.retention_days*86400; removed=0
        with self.lock:
            for path in self.directory.glob("syslog-*.jsonl"):
                try:
                    if path.is_file() and path.stat().st_mtime < cutoff: path.unlink(); removed+=1
                except OSError as exc: logging.warning("Cannot remove expired log %s: %s",path,exc)
        return removed

class Forwarder:
    def __init__(self,config: dict[str,Any]):
        self.config=config; self.enabled=bool(config.get("enabled")); self.lock=threading.Lock(); self.forwarded=0; self.errors=0
    def send(self,event: dict[str,Any]) -> None:
        if not self.enabled: return
        cfg=self.config; host=cfg.get("host"); port=int(cfg.get("port",514))
        if not host:
            logging.error("Forwarding enabled but forward.host is empty"); self.errors+=1; return
        protocol=cfg.get("protocol","tcp"); payload=(json.dumps(event,ensure_ascii=False,separators=(",",":"))+"\n").encode()
        sock=None
        try:
            if protocol in ("tcp","tls"): sock=socket.create_connection((host,port),timeout=float(cfg.get("timeout",3)))
            else: sock=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
            if protocol=="tls":
                context=ssl.create_default_context()
                if not cfg.get("tls_verify",True): context.check_hostname=False; context.verify_mode=ssl.CERT_NONE
                sock=context.wrap_socket(sock,server_hostname=host)
            sock.settimeout(float(cfg.get("timeout",3)))
            if protocol in ("tcp","tls"): sock.sendall(payload)
            else: sock.sendto(payload.rstrip(b"\n"),(host,port))
            with self.lock: self.forwarded+=1
        except (OSError,ValueError) as exc:
            with self.lock: self.errors+=1
            logging.warning("Forwarding failed to %s:%s: %s",host,port,exc)
        finally:
            if sock:
                try: sock.close()
                except OSError: pass

class Receiver:
    def __init__(self,config: dict[str,Any]):
        self.config=config; self.policy=SourcePolicy(config.get("allowed_sources",[]))
        self.store=JsonlStore(config["output_dir"],int(config["max_file_mb"]),int(config["retention_days"]))
        self.forwarder=Forwarder(config.get("forward",{})); self.events=queue.Queue(maxsize=int(config["queue_size"]))
        self.stop_event=threading.Event(); self.stats={"received":0,"stored":0,"rejected":0,"dropped":0,"oversized":0}
        self.stats_lock=threading.Lock(); self.writer=threading.Thread(target=self._writer,name="syslog-writer",daemon=True); self.servers=[]
    def ingest(self,raw: bytes,peer: tuple[str,int]) -> None:
        ip,port=peer[0],int(peer[1])
        if not self.policy.permits(ip):
            with self.stats_lock: self.stats["rejected"]+=1
            return
        if len(raw)>int(self.config["max_message_bytes"]):
            with self.stats_lock: self.stats["oversized"]+=1
            return
        message=raw.decode("utf-8",errors="replace").rstrip("\x00\r\n")
        if not message: return
        event=parse_syslog(message,ip,port)
        with self.stats_lock: self.stats["received"]+=1
        try: self.events.put_nowait(event)
        except queue.Full:
            with self.stats_lock: self.stats["dropped"]+=1
    def _writer(self):
        while not self.stop_event.is_set() or not self.events.empty():
            try: event=self.events.get(timeout=.25)
            except queue.Empty: continue
            try:
                self.store.write(event)
                with self.stats_lock: self.stats["stored"]+=1
                self.forwarder.send(event)
            except OSError as exc: logging.error("Storage write failed: %s",exc)
            finally: self.events.task_done()
    def start(self):
        self.writer.start(); receiver=self
        class UDPHandler(socketserver.BaseRequestHandler):
            def handle(self): receiver.ingest(self.request[0],self.client_address)
        class TCPHandler(socketserver.StreamRequestHandler):
            def handle(self):
                limit=int(receiver.config["max_message_bytes"])
                while not receiver.stop_event.is_set():
                    line=self.rfile.readline(limit+1)
                    if not line: break
                    if len(line)>limit and not line.endswith(b"\n"):
                        while line and not line.endswith(b"\n"): line=self.rfile.readline(limit+1)
                        with receiver.stats_lock: receiver.stats["oversized"]+=1
                        continue
                    receiver.ingest(line,self.client_address)
        host=self.config["host"]
        if self.config.get("enable_udp",True):
            server=socketserver.ThreadingUDPServer((host,int(self.config["udp_port"])),UDPHandler); server.daemon_threads=True
            threading.Thread(target=server.serve_forever,daemon=True,name="syslog-udp").start(); self.servers.append(server)
            logging.info("UDP listener active on %s:%s",host,self.config["udp_port"])
        if self.config.get("enable_tcp",True):
            server=socketserver.ThreadingTCPServer((host,int(self.config["tcp_port"])),TCPHandler); server.daemon_threads=True; server.allow_reuse_address=True
            threading.Thread(target=server.serve_forever,daemon=True,name="syslog-tcp").start(); self.servers.append(server)
            logging.info("TCP listener active on %s:%s",host,self.config["tcp_port"])
        if not self.servers: raise ValueError("Enable at least one of UDP or TCP")
    def run(self):
        self.start()
        try:
            while not self.stop_event.wait(30):
                removed=self.store.cleanup()
                with self.stats_lock: snapshot=dict(self.stats)
                logging.info("Stats=%s forwarded=%d forward_errors=%d expired_files_removed=%d",snapshot,self.forwarder.forwarded,self.forwarder.errors,removed)
        except KeyboardInterrupt: logging.info("Shutdown requested")
        finally: self.shutdown()
    def shutdown(self):
        self.stop_event.set()
        for server in self.servers: server.shutdown(); server.server_close()
        self.writer.join(timeout=15)
        logging.info("Final stats: %s",self.stats)

def load_config(path: str|None) -> dict[str,Any]:
    cfg=json.loads(json.dumps(DEFAULTS))
    if path:
        try: supplied=json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError,json.JSONDecodeError) as exc: raise ValueError(f"Cannot load config: {exc}") from exc
        if not isinstance(supplied,dict): raise ValueError("Configuration root must be a JSON object")
        for key,value in supplied.items():
            if key=="forward" and isinstance(value,dict): cfg["forward"].update(value)
            else: cfg[key]=value
    for key in ("udp_port","tcp_port"):
        if not 1<=int(cfg[key])<=65535: raise ValueError(f"{key} must be between 1 and 65535")
    for key in ("queue_size","max_message_bytes","max_file_mb"):
        if int(cfg[key])<1: raise ValueError(f"{key} must be positive")
    if cfg["forward"].get("protocol","tcp") not in ("tcp","udp","tls"): raise ValueError("forward.protocol must be tcp, udp, or tls")
    if not 0<=int(cfg["retention_days"])<=36500: raise ValueError("retention_days must be between 0 and 36500")
    return cfg

def main() -> int:
    parser=argparse.ArgumentParser(description=APP_NAME)
    parser.add_argument("-c","--config",help="JSON configuration file")
    parser.add_argument("--host"); parser.add_argument("--udp-port",type=int); parser.add_argument("--tcp-port",type=int)
    parser.add_argument("--output-dir"); parser.add_argument("--check-config",action="store_true")
    parser.add_argument("--version",action="version",version="1.0.0")
    args=parser.parse_args()
    try:
        cfg=load_config(args.config)
        for key,value in (("host",args.host),("udp_port",args.udp_port),("tcp_port",args.tcp_port),("output_dir",args.output_dir)):
            if value is not None: cfg[key]=value
        if args.check_config: print("Configuration is valid."); return 0
        logging.basicConfig(level=logging.INFO,format="%(asctime)s %(levelname)s %(threadName)s: %(message)s")
        Receiver(cfg).run(); return 0
    except (ValueError,OSError,json.JSONDecodeError) as exc:
        print(f"Error: {exc}",file=sys.stderr); return 2

if __name__=="__main__": raise SystemExit(main())
