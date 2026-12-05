#!/usr/bin/env python3
"""Automated Disk Cleanup for Linux: conservative, policy-driven log/temp cleanup."""
from __future__ import annotations
import argparse, json, logging, os, shutil, stat, sys, time
from pathlib import Path

DEFAULT_ROOTS = ["/var/tmp", "/tmp"]
DEFAULT_PATTERNS = ["*.log", "*.log.*", "*.tmp", "*.temp", "*.old", "*.gz"]
POLICIES = [(85, 7), (75, 14), (0, 30)]  # used percent => minimum age in days

def disk_used_percent(path: Path) -> float:
    usage = shutil.disk_usage(path)
    return 100.0 * usage.used / usage.total if usage.total else 0.0

def min_age_days(used: float, normal: int, pressured: int, critical: int) -> int:
    return critical if used >= 95 else pressured if used >= 85 else normal

def is_candidate(path: Path, patterns: list[str]) -> bool:
    import fnmatch
    return any(fnmatch.fnmatch(path.name, p) for p in patterns)

def scan(roots: list[Path], patterns: list[str], age_days: int, max_bytes: int):
    cutoff = time.time() - age_days * 86400
    for root in roots:
        if not root.exists() or not root.is_dir():
            logging.warning("Skipping missing/non-directory root: %s", root); continue
        for base, dirs, files in os.walk(root, followlinks=False):
            dirs[:] = [d for d in dirs if not (Path(base) / d).is_symlink()]
            for name in files:
                p = Path(base) / name
                try:
                    st = p.lstat()
                    if not stat.S_ISREG(st.st_mode) or st.st_mtime > cutoff: continue
                    if not is_candidate(p, patterns): continue
                    if max_bytes and st.st_size > max_bytes: continue
                    yield p, st.st_size
                except OSError as e:
                    logging.warning("Cannot inspect %s: %s", p, e)

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", action="append", default=None, help="Cleanup root; repeatable. Defaults: /tmp and /var/tmp")
    ap.add_argument("--age-days", type=int, default=30, help="Normal minimum file age (default: 30)")
    ap.add_argument("--pressure-age-days", type=int, default=14, help="Minimum age when disk is >=85%% used")
    ap.add_argument("--critical-age-days", type=int, default=7, help="Minimum age when disk is >=95%% used")
    ap.add_argument("--patterns", default=",".join(DEFAULT_PATTERNS), help="Comma-separated filename globs")
    ap.add_argument("--max-file-mb", type=int, default=0, help="Skip files larger than this; 0 means unlimited")
    ap.add_argument("--apply", action="store_true", help="Actually delete; otherwise dry-run")
    ap.add_argument("--json", action="store_true", help="Emit JSON report")
    ap.add_argument("--log-file", help="Optional audit log path")
    args = ap.parse_args()
    if min(args.age_days, args.pressure_age_days, args.critical_age_days) < 0:
        ap.error("age values must be non-negative")
    logging.basicConfig(filename=args.log_file, level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    roots = [Path(p).resolve() for p in (args.root or DEFAULT_ROOTS)]
    patterns = [p.strip() for p in args.patterns.split(",") if p.strip()]
    try: used = disk_used_percent(roots[0] if roots[0].exists() else Path("/"))
    except OSError as e: logging.error("Disk usage unavailable: %s", e); return 2
    age = min_age_days(used, args.age_days, args.pressure_age_days, args.critical_age_days)
    candidates, removed, reclaimed = [], 0, 0
    for p, size in scan(roots, patterns, age, args.max_file_mb * 1024 * 1024):
        candidates.append({"path": str(p), "bytes": size})
        if args.apply:
            try: p.unlink(); removed += 1; reclaimed += size; logging.info("Deleted %s (%d bytes)", p, size)
            except OSError as e: logging.error("Delete failed %s: %s", p, e)
    report = {"mode": "apply" if args.apply else "dry-run", "disk_used_percent": round(used, 2),
              "effective_min_age_days": age, "candidate_count": len(candidates),
              "deleted_count": removed, "reclaimed_bytes": reclaimed, "candidates": candidates}
    print(json.dumps(report, indent=2) if args.json else
          f"Disk used: {used:.1f}% | age policy: {age} days | candidates: {len(candidates)} | deleted: {removed} | reclaimed: {reclaimed} bytes\n" +
          "\n".join(f"  {x['path']} ({x['bytes']} bytes)" for x in candidates))
    return 0
if __name__ == "__main__": sys.exit(main())
