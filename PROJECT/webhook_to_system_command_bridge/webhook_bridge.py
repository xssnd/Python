#!/usr/bin/env python3
"""Authenticated, allowlisted CI/CD command bridge. Never accepts arbitrary commands."""
from __future__ import annotations
import argparse, hashlib, hmac, ipaddress, json, logging, os, re, sqlite3, subprocess, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MAX_BODY = 64 * 1024
CLOCK_SKEW = 300
ACTION_ID = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
REQUEST_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
NONCE = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
LOG = logging.getLogger("webhook_bridge")

def load_config(path: Path) -> dict:
    if not path.is_file():
        raise ValueError("Config file does not exist")
    mode = path.stat().st_mode
    if mode & 0o022:
        raise ValueError("Config must not be group/world writable (chmod 600)")
    cfg = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(cfg.get("keys"), dict) or not cfg["keys"]:
        raise ValueError("Config requires keys mapping key_id to environment variable name")
    if not isinstance(cfg.get("actions"), dict) or not cfg["actions"]:
        raise ValueError("Config requires at least one action")
    networks = cfg.get("allowed_clients", [])
    if not isinstance(networks, list):
        raise ValueError("allowed_clients must be a list of IPs/CIDRs")
    for net in networks:
        ipaddress.ip_network(net, strict=False)
    for key_id, env_name in cfg["keys"].items():
        if not ACTION_ID.fullmatch(key_id) or not isinstance(env_name, str) or not env_name:
            raise ValueError("Invalid key ID or environment variable name")
    for action_id, action in cfg["actions"].items():
        if not ACTION_ID.fullmatch(action_id) or not isinstance(action, dict):
            raise ValueError(f"Invalid action: {action_id}")
        argv = action.get("argv")
        if not isinstance(argv, list) or not argv or not all(isinstance(x, str) and x for x in argv):
            raise ValueError(f"Action {action_id}: argv must be a non-empty list of strings")
        if action.get("cwd") and not Path(action["cwd"]).is_absolute():
            raise ValueError(f"Action {action_id}: cwd must be absolute")
        timeout = action.get("timeout", 300)
        if isinstance(timeout, bool) or not isinstance(timeout, int) or not 1 <= timeout <= 3600:
            raise ValueError(f"Action {action_id}: timeout must be an integer from 1 to 3600")
    limit = cfg.get("max_concurrent_actions", 3)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
        raise ValueError("max_concurrent_actions must be 1..100")
    return cfg

class ReplayStore:
    def __init__(self, db_path: str):
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.lock = threading.Lock()
        with self.connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS nonces (nonce TEXT PRIMARY KEY, ts INTEGER NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS requests (request_id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, created INTEGER NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY, ts INTEGER, key_id TEXT, action TEXT, status TEXT, detail TEXT)")
        try: os.chmod(self.path, 0o600)
        except OSError: pass
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.execute("PRAGMA journal_mode=WAL")
        return db
    def claim(self, nonce: str, ts: int, request_id: str, fingerprint: str) -> str:
        with self.lock, self.connect() as db:
            db.execute("DELETE FROM nonces WHERE ts < ?", (int(time.time()) - 86400,))
            db.execute("DELETE FROM requests WHERE created < ?", (int(time.time()) - 86400,))
            try:
                db.execute("INSERT INTO nonces(nonce,ts) VALUES(?,?)", (nonce, ts))
            except sqlite3.IntegrityError:
                return "replay"
            if request_id:
                row = db.execute("SELECT fingerprint FROM requests WHERE request_id=?", (request_id,)).fetchone()
                if row:
                    return "duplicate" if hmac.compare_digest(row[0], fingerprint) else "conflict"
                db.execute("INSERT INTO requests(request_id,fingerprint,created) VALUES(?,?,?)", (request_id,fingerprint,int(time.time())))
            return "ok"
    def audit(self, key_id, action, status, detail=""):
        with self.lock, self.connect() as db:
            db.execute("INSERT INTO audit(ts,key_id,action,status,detail) VALUES(?,?,?,?,?)",
                       (int(time.time()), key_id, action, status, detail[:500]))

def make_handler(cfg: dict, store: ReplayStore):
    semaphore = threading.BoundedSemaphore(cfg.get("max_concurrent_actions", 3))
    allowed = [ipaddress.ip_network(x, strict=False) for x in cfg.get("allowed_clients", [])]
    class Handler(BaseHTTPRequestHandler):
        server_version = "WebhookBridge"
        sys_version = ""
        def respond(self, code, payload):
            data = json.dumps(payload, separators=(",", ":")).encode()
            self.send_response(code); self.send_header("Content-Type","application/json")
            self.send_header("Content-Length",str(len(data))); self.send_header("Cache-Control","no-store")
            self.send_header("X-Content-Type-Options","nosniff"); self.end_headers()
            self.wfile.write(data)
        def do_GET(self):
            self.respond(200, {"status":"ok"}) if self.path == "/health" else self.respond(404, {"error":"not found"})
        def do_POST(self):
            if self.path != "/webhook":
                self.respond(404, {"error":"not found"}); return
            try:
                lengths = self.headers.get_all("Content-Length", [])
                if len(lengths) != 1 or not lengths[0].isdigit():
                    self.respond(400, {"error":"invalid content length"}); return
                length = int(lengths[0])
            except (ValueError, TypeError):
                self.respond(400, {"error":"invalid content length"}); return
            if length <= 0:
                self.respond(400, {"error":"empty payload"}); return
            if length > MAX_BODY:
                self.respond(413, {"error":"payload too large"}); return
            try: raw = self.rfile.read(length)
            except (OSError, TimeoutError):
                self.respond(400, {"error":"incomplete body"}); return
            if len(raw) != length:
                self.respond(400, {"error":"incomplete body"}); return
            try:
                client = ipaddress.ip_address(self.client_address[0])
                if allowed and not any(client in net for net in allowed):
                    self.respond(403, {"error":"client not allowed"}); return
            except ValueError:
                self.respond(403, {"error":"invalid client address"}); return
            key_id = self.headers.get("X-Webhook-Key", "")
            timestamp = self.headers.get("X-Webhook-Timestamp", "")
            nonce = self.headers.get("X-Webhook-Nonce", "")
            signature = self.headers.get("X-Webhook-Signature", "")
            env_name = cfg["keys"].get(key_id)
            if not env_name or not ACTION_ID.fullmatch(key_id):
                self.respond(401, {"error":"authentication failed"}); return
            secret = os.environ.get(env_name, "")
            if len(secret) < 32:
                LOG.error("Signing secret environment variable is unset or too short")
                self.respond(503, {"error":"server key configuration error"}); return
            if not timestamp.isascii() or not timestamp.isdigit() or len(timestamp) > 12 or abs(int(time.time())-int(timestamp)) > CLOCK_SKEW:
                self.respond(401, {"error":"expired timestamp"}); return
            if not NONCE.fullmatch(nonce):
                self.respond(400, {"error":"invalid nonce"}); return
            expected = hmac.new(secret.encode(), timestamp.encode()+b"."+nonce.encode()+b"."+raw, hashlib.sha256).hexdigest()
            if not re.fullmatch(r"[0-9a-fA-F]{64}", signature) or not hmac.compare_digest(expected, signature.lower()):
                self.respond(401, {"error":"authentication failed"}); return
            try: payload = json.loads(raw.decode("utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError):
                self.respond(400, {"error":"invalid JSON"}); return
            if not isinstance(payload, dict) or set(payload)-{"action","request_id"} or "action" not in payload:
                self.respond(400, {"error":"expected action and optional request_id"}); return
            action_id = payload["action"]
            if not isinstance(action_id,str) or action_id not in cfg["actions"]:
                self.respond(403, {"error":"action not allowed"}); return
            request_id = payload.get("request_id", "")
            if request_id and (not isinstance(request_id,str) or not REQUEST_ID.fullmatch(request_id)):
                self.respond(400, {"error":"invalid request_id"}); return
            action = cfg["actions"][action_id]
            if action.get("enabled",True) is not True:
                store.audit(key_id,action_id,"rejected","disabled"); self.respond(403,{"error":"action disabled"}); return
            fingerprint = hashlib.sha256(raw).hexdigest()
            claim = store.claim(nonce,int(timestamp),request_id,fingerprint)
            if claim == "replay":
                self.respond(409,{"error":"replayed request"}); return
            if claim == "duplicate":
                self.respond(200,{"status":"duplicate","request_id":request_id}); return
            if claim == "conflict":
                self.respond(409,{"error":"request_id already used with different payload"}); return
            if not semaphore.acquire(blocking=False):
                store.audit(key_id,action_id,"rejected","concurrency limit"); self.respond(429,{"error":"busy"}); return
            store.audit(key_id,action_id,"accepted",request_id)
            self.respond(202,{"status":"accepted","action":action_id,"request_id":request_id})
            threading.Thread(target=self.run_action,args=(action,key_id,action_id,semaphore,store),daemon=True).start()
        @staticmethod
        def run_action(action,key_id,action_id,semaphore,store):
            try:
                result = subprocess.run(action["argv"],cwd=action.get("cwd"),
                    env={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin",**action.get("env",{})},
                    stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                    text=True,timeout=action.get("timeout",300),check=False,shell=False)
                store.audit(key_id,action_id,"success" if result.returncode==0 else "failed",f"exit={result.returncode}")
            except subprocess.TimeoutExpired: store.audit(key_id,action_id,"timeout","execution timed out")
            except Exception: store.audit(key_id,action_id,"error","execution exception"); LOG.exception("Action failed")
            finally: semaphore.release()
        def log_message(self,fmt,*args): LOG.info("%s - %s",self.client_address[0],fmt%args)
    return Handler

def main():
    parser=argparse.ArgumentParser(description="Secure allowlisted webhook-to-command bridge")
    parser.add_argument("--config",default="config.json")
    args=parser.parse_args()
    try: cfg=load_config(Path(args.config))
    except (ValueError,OSError,json.JSONDecodeError) as exc:
        parser.error(str(exc))
    logging.basicConfig(level=getattr(logging,cfg.get("log_level","INFO").upper(),logging.INFO),format="%(asctime)s %(levelname)s %(message)s")
    store=ReplayStore(cfg.get("sqlite_path","./bridge_state.sqlite3"))
    server=ThreadingHTTPServer((cfg.get("host","127.0.0.1"),int(cfg.get("port",9080))),make_handler(cfg,store))
    server.daemon_threads=True
    LOG.warning("Listening on %s:%d; use trusted TLS proxy for remote access",*server.server_address[:2])
    try: server.serve_forever()
    except KeyboardInterrupt: LOG.info("Shutting down")
    finally: server.shutdown(); server.server_close()

if __name__=="__main__": main()
