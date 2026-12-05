#!/usr/bin/env python3
"""HTTP(S) synthetic login transaction tester. Use only against authorized systems."""
from __future__ import annotations
import argparse, csv, json, re, statistics, sys, time
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin
import requests

@dataclass
class Step:
    name: str
    url: str
    status: int | None
    elapsed_ms: float
    ok: bool
    detail: str = ""

def load_config(path):
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f)
    for key in ("base_url", "login_path", "dashboard_path", "username_env", "password_env"):
        if not cfg.get(key): raise ValueError(f"Missing config key: {key}")
    if not cfg["base_url"].startswith(("http://", "https://")):
        raise ValueError("base_url must use http:// or https://")
    return cfg

def env_secret(name):
    import os
    value = os.environ.get(name)
    if not value: raise ValueError(f"Environment variable {name!r} is not set")
    return value

def extract_token(text, cfg):
    # Configurable regex can target application-specific hidden inputs or meta tags.
    pattern = cfg.get("csrf_regex", r'name=["\']csrf(?:middleware)?token["\']\s+value=["\']([^"\']+)')
    match = re.search(pattern, text, re.I)
    if match: return match.group(1)
    return None

def run_transaction(cfg):
    base = cfg["base_url"].rstrip("/") + "/"
    sess = requests.Session()
    sess.verify = cfg.get("verify_tls", True)
    sess.headers.update({"User-Agent": cfg.get("user_agent", "EndpointSyntheticTester/1.0")})
    timeout = float(cfg.get("timeout_seconds", 15))
    steps = []
    token = None
    login_url = urljoin(base, cfg["login_path"].lstrip("/"))
    def request_step(name, method, url, **kwargs):
        started = time.perf_counter()
        try:
            response = sess.request(method, url, timeout=timeout, allow_redirects=True, **kwargs)
            elapsed = (time.perf_counter()-started)*1000
            expected = cfg.get("expected_status", {}).get(name, [200, 204])
            ok = response.status_code in expected
            detail = f"HTTP {response.status_code}"
            steps.append(Step(name,url,response.status_code,round(elapsed,2),ok,detail))
            return response
        except requests.RequestException as exc:
            elapsed = (time.perf_counter()-started)*1000
            steps.append(Step(name,url,None,round(elapsed,2),False,type(exc).__name__))
            return None
    first = request_step("csrf_get","GET",login_url)
    if first is None or not steps[-1].ok: return steps
    token = extract_token(first.text,cfg)
    if not token:
        token = next((v for k,v in sess.cookies.items() if k.lower() in cfg.get("csrf_cookie_names",["csrftoken","csrf_token","xsrf-token"])),None)
    if not token and cfg.get("csrf_required",True):
        steps.append(Step("csrf_extract",login_url,first.status_code,0,False,"CSRF token not found"))
        return steps
    username, password = env_secret(cfg["username_env"]), env_secret(cfg["password_env"])
    fields = dict(cfg.get("login_fields",{"username":"{username}","password":"{password}"}))
    for key,val in list(fields.items()):
        fields[key] = val.replace("{username}",username).replace("{password}",password)
    if token:
        fields[cfg.get("csrf_field","csrf_token")] = token
    method = cfg.get("login_method","POST").upper()
    content_type = cfg.get("login_content_type","form").lower()
    kwargs = {"json":fields} if content_type=="json" else {"data":fields}
    login = request_step("login_post",method,login_url,**kwargs)
    if login is None or not steps[-1].ok: return steps
    success_text = cfg.get("login_success_text")
    failure_text = cfg.get("login_failure_text")
    if success_text and success_text not in login.text:
        steps.append(Step("login_assert",login.url,login.status_code,0,False,"Success marker missing"))
        return steps
    if failure_text and failure_text in login.text:
        steps.append(Step("login_assert",login.url,login.status_code,0,False,"Failure marker found"))
        return steps
    dash_url=urljoin(base,cfg["dashboard_path"].lstrip("/"))
    dash=request_step("dashboard_get","GET",dash_url)
    if dash is not None and steps[-1].ok:
        marker=cfg.get("dashboard_text")
        if marker and marker not in dash.text:
            steps.append(Step("dashboard_assert",dash.url,dash.status_code,0,False,"Dashboard marker missing"))
    return steps

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("-c","--config",required=True,help="JSON configuration file")
    p.add_argument("--interval",type=float,default=0,help="Repeat interval in seconds (0=once)")
    p.add_argument("--count",type=int,default=1,help="Number of transactions (0=infinite when interval > 0)")
    p.add_argument("--json-out",help="Append JSONL results to this file")
    p.add_argument("--csv-out",help="Append step rows to this CSV file")
    args=p.parse_args()
    if args.interval<0 or args.count<0: p.error("interval/count cannot be negative")
    try: cfg=load_config(args.config)
    except (OSError,ValueError,json.JSONDecodeError) as e: print(f"Config error: {e}",file=sys.stderr); return 2
    samples=[]; iteration=0; all_passed=True
    try:
        while args.count==0 or iteration<args.count:
            iteration+=1; started=datetime.now(timezone.utc).isoformat()
            steps=run_transaction(cfg); passed=bool(steps) and all(s.ok for s in steps); all_passed = all_passed and passed
            total=round(sum(s.elapsed_ms for s in steps),2); samples.append(total)
            record={"timestamp":started,"success":passed,"total_ms":total,"steps":[asdict(s) for s in steps]}
            print(f"{started} {'PASS' if passed else 'FAIL'} total={total:.2f}ms")
            for s in steps: print(f"  {s.name:18} {'OK' if s.ok else 'FAIL':4} {s.elapsed_ms:9.2f} ms {s.detail}")
            if args.json_out:
                with open(args.json_out,"a",encoding="utf-8") as f: f.write(json.dumps(record)+"\n")
            if args.csv_out:
                exists=Path(args.csv_out).exists()
                with open(args.csv_out,"a",newline="",encoding="utf-8") as f:
                    w=csv.DictWriter(f,fieldnames=["timestamp","success","name","url","status","elapsed_ms","ok","detail"])
                    if not exists: w.writeheader()
                    for s in steps: w.writerow({"timestamp":started,"success":passed,**asdict(s)})
            if args.count and iteration>=args.count: break
            if args.interval<=0: break
            time.sleep(args.interval)
    except KeyboardInterrupt: print("\nStopped.")
    if samples:
        ordered=sorted(samples)
        print(f"Transactions={len(samples)} min={min(samples):.2f}ms avg={statistics.mean(samples):.2f}ms max={max(samples):.2f}ms p95={ordered[min(len(ordered)-1,int(.95*len(ordered)))]:.2f}ms")
    return 0 if samples and all_passed else 1

if __name__=="__main__": raise SystemExit(main())
