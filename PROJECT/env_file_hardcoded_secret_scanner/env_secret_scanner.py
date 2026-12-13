#!/usr/bin/env python3
"""Cross-platform, read-only scanner for exposed environment values and hardcoded secrets."""
from __future__ import annotations
import argparse, csv, fnmatch, json, os, re, stat, sys
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

VERSION = "1.0.0"
EXCLUDED = {".git", ".hg", ".svn", ".venv", "venv", "node_modules", "__pycache__", ".tox", "vendor", "dist", "build", ".terraform"}
EXTENSIONS = {".py",".js",".jsx",".ts",".tsx",".java",".go",".rb",".php",".cs",".c",".h",".cpp",".rs",".sh",".bash",".ps1",".bat",".yaml",".yml",".json",".toml",".ini",".cfg",".conf",".properties",".xml",".tf",".hcl",".sql",".md",".txt",".env",".pem",".key",".p12",".pfx",".crt",".cer"}
PLACEHOLDERS = {"", "null", "none", "changeme", "change_me", "your_secret", "your_api_key", "example", "placeholder", "xxxxxxxx", "********", "redacted"}
BINARY = {".png",".jpg",".jpeg",".gif",".webp",".ico",".pdf",".zip",".gz",".7z",".exe",".dll",".so",".dylib",".pyc",".class",".jar",".db",".sqlite"}
ASSIGNMENT = re.compile(r"""(?ix)(?P<key>[A-Z0-9_.-]*(?:PASSWORD|PASSWD|PWD|SECRET|TOKEN|API_KEY|APIKEY|ACCESS_KEY|CLIENT_SECRET|PRIVATE_KEY|DATABASE_URL|DB_URL)[A-Z0-9_.-]*)\s*[:=]\s*(?P<value>[^,\s#;]+|'[^']*'|"[^"]*")""")
RULES = [
 ("AWS access key",r"\bAKIA[0-9A-Z]{16}\b","high"),
 ("GitHub token",r"\bgh[pousr]_[A-Za-z0-9_]{30,}\b","critical"),
 ("GitLab token",r"\bglpat-[A-Za-z0-9_-]{20,}\b","high"),
 ("Slack token",r"\bxox[baprs]-[A-Za-z0-9-]{20,}\b","high"),
 ("Google API key",r"\bAIza[0-9A-Za-z_-]{35}\b","high"),
 ("Stripe live secret",r"\bsk_live_[0-9A-Za-z]{16,}\b","critical"),
 ("JWT-like token",r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{8,}\b","medium"),
 ("Private key block",r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----","critical"),
 ("Database URI with password",r"\b(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis)://[^/\s:@]+:[^@\s/]+@", "high"),
 ("HTTP basic-auth URL",r"\bhttps?://[^/\s:@]+:[^@\s/]+@", "medium"),
]
COMPILED = [(n,re.compile(p,re.I if "URI" in n else 0),s) for n,p,s in RULES]

@dataclass
class Finding:
    path: str
    line: int
    rule: str
    severity: str
    variable: str = ""
    snippet: str = ""

def redact(line: str) -> str:
    line = re.sub(r"(?i)(password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|client[_-]?secret|private[_-]?key|database[_-]?url|db[_-]?url)(\s*[:=]\s*)(['\"]?)[^,\s;'\"]+", r"\1\2\3[REDACTED]", line)
    line = re.sub(r"(://[^:/\s]+:)[^@/\s]+@", r"\1[REDACTED]@", line)
    for _, pattern, _ in COMPILED:
        line = pattern.sub("[REDACTED]", line)
    return line.strip()[:220]

def inspect_line(line: str):
    hits = []
    for name, pattern, severity in COMPILED:
        if pattern.search(line):
            hits.append((name,severity,""))
    for match in ASSIGNMENT.finditer(line):
        value = match.group("value").strip("'\"")
        if len(value) >= 6 and value.lower() not in PLACEHOLDERS and not value.startswith(("$", "\${", "{{", "%", "<")):
            hits.append(("Hardcoded secret assignment","high",match.group("key")))
    return list(dict.fromkeys(hits))

def build_parser():
    p=argparse.ArgumentParser(description="Read-only cross-platform .env and hardcoded-secret scanner.")
    p.add_argument("path",nargs="?",default=".",help="Project directory")
    p.add_argument("--format",choices=("text","json","csv"),default="text")
    p.add_argument("--output",help="Report path; stdout if omitted")
    p.add_argument("--max-size",type=int,default=5,help="Skip files larger than MiB")
    p.add_argument("--include-hidden",action="store_true")
    p.add_argument("--exclude-dir",action="append",default=[])
    p.add_argument("--extensions",help="Comma-separated extension allowlist")
    p.add_argument("--fail-on",choices=("low","medium","high","critical"),default="critical")
    p.add_argument("--verbose",action="store_true")
    p.add_argument("--version",action="version",version=VERSION)
    return p

def main():
    args=build_parser().parse_args()
    root=Path(args.path).expanduser().resolve()
    if not root.is_dir():
        print(f"Error: target directory not found: {root}",file=sys.stderr); return 2
    if args.max_size < 1:
        print("Error: --max-size must be positive.",file=sys.stderr); return 2
    extensions={("." + x.strip().lstrip(".")).lower() for x in args.extensions.split(",") if x.strip()} if args.extensions else EXTENSIONS
    excluded=EXCLUDED|set(args.exclude_dir)
    findings=[]; scanned=skipped=errors=total_bytes=0
    for current,dirs,files in os.walk(root,followlinks=False):
        dirs[:]=[d for d in dirs if d not in excluded and (args.include_hidden or not d.startswith("."))]
        for name in files:
            path=Path(current)/name
            rel=path.relative_to(root)
            if path.is_symlink() or (not args.include_hidden and any(x.startswith(".") for x in rel.parts[:-1])) or path.suffix.lower() in BINARY or (path.suffix.lower() not in extensions and name.lower() not in {".env",".env.local",".env.production",".npmrc",".pypirc","credentials","id_rsa","id_ed25519"}):
                skipped+=1; continue
            try:
                size=path.stat().st_size
                if size>args.max_size*1024*1024: skipped+=1; continue
                with path.open("rb") as f:
                    sample=f.read(4096)
                if b"\0" in sample: skipped+=1; continue
                with path.open("r",encoding="utf-8",errors="replace") as f:
                    for number,line in enumerate(f,1):
                        for rule,severity,variable in inspect_line(line[:20000]):
                            findings.append(Finding(rel.as_posix(),number,rule,severity,variable,redact(line)))
                scanned+=1; total_bytes+=size
                if path.suffix.lower() in {".pem",".key",".p12",".pfx"} or name.lower() in {"id_rsa","id_ed25519"}:
                    if os.name!="nt":
                        mode=stat.S_IMODE(path.stat().st_mode)
                        if mode & 0o077: findings.append(Finding(rel.as_posix(),0,"Private-key file permissions too broad","high",snippet=f"POSIX mode {mode:04o}; restrict to owner."))
            except OSError as exc:
                errors+=1
                if args.verbose: print(f"[WARN] {path}: {exc}",file=sys.stderr)
    stats={"files_scanned":scanned,"files_skipped":skipped,"errors":errors,"bytes_scanned":total_bytes}
    if args.format=="json":
        report=json.dumps({"tool":"env_secret_scanner","version":VERSION,"generated_at":datetime.now(timezone.utc).isoformat(),"target":str(root),"summary":stats,"findings":[asdict(x) for x in findings],"notice":"Pattern-based scan; no findings does not prove absence of secrets."},indent=2)
    elif args.format=="csv":
        import io
        out=io.StringIO(); writer=csv.DictWriter(out,fieldnames=list(asdict(Finding("",0,"","")).keys())); writer.writeheader(); writer.writerows(asdict(x) for x in findings); report=out.getvalue()
    else:
        lines=["ENV FILE & HARDCODED SECRET SCANNER",f"Target: {root}",f"Scanned: {scanned} | Skipped: {skipped} | Errors: {errors}",f"Bytes inspected: {total_bytes:,}","-"*72]
        order={"low":1,"medium":2,"high":3,"critical":4}
        for x in sorted(findings,key=lambda f:(-order[f.severity],f.path,f.line)):
            lines.append(f"[{x.severity.upper()}] {x.path}:{x.line} | {x.rule}"+(f" | {x.variable}" if x.variable else ""))
            if x.snippet: lines.append("    "+x.snippet)
        if not findings: lines.append("No matching patterns found. This does not prove the project is secret-free.")
        lines += ["-"*72,"Reports redact detected values. Rotate confirmed exposed credentials."]
        report="\n".join(lines)+"\n"
    if args.output:
        try:
            dest=Path(args.output).expanduser(); dest.parent.mkdir(parents=True,exist_ok=True); dest.write_text(report,encoding="utf-8")
            if os.name!="nt": os.chmod(dest,0o600)
            print(f"Report written: {dest}")
        except OSError as exc: print(f"Error writing report: {exc}",file=sys.stderr); return 2
    else: print(report,end="")
    rank={"low":1,"medium":2,"high":3,"critical":4}; threshold=rank[args.fail_on]
    return 1 if any(rank[x.severity]>=threshold for x in findings) else 0

if __name__=="__main__":
    raise SystemExit(main())
