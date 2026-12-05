#!/usr/bin/env python3
"""Automated Disk Cleanup for Windows: conservative, policy-driven log/temp cleanup."""
from __future__ import annotations
import argparse, fnmatch, json, logging, os, shutil, stat, sys, time
from pathlib import Path

DEFAULT_ROOTS = [os.environ.get("TEMP", r"C:\Windows\Temp")]
DEFAULT_PATTERNS = ["*.log", "*.log.*", "*.tmp", "*.temp", "*.old", "*.bak"]
def used_percent(path: Path) -> float:
    u = shutil.disk_usage(path)
    return 100 * u.used / u.total if u.total else 0.0
def effective_age(used: float, normal: int, pressure: int, critical: int) -> int:
    return critical if used >= 95 else pressure if used >= 85 else normal
def candidates(roots: list[Path], patterns: list[str], age: int, max_bytes: int):
    cutoff = time.time() - age * 86400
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
                    if not any(fnmatch.fnmatch(p.name.lower(), pat.lower()) for pat in patterns): continue
                    if max_bytes and st.st_size > max_bytes: continue
                    yield p, st.st_size
                except OSError as e: logging.warning("Cannot inspect %s: %s", p, e)
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", action="append", default=None, help="Cleanup root; repeatable (default: current user's TEMP)")
    ap.add_argument("--age-days", type=int, default=30)
    ap.add_argument("--pressure-age-days", type=int, default=14, help="Use when disk is >=85%% full")
    ap.add_argument("--critical-age-days", type=int, default=7, help="Use when disk is >=95%% full")
    ap.add_argument("--patterns", default=",".join(DEFAULT_PATTERNS))
    ap.add_argument("--max-file-mb", type=int, default=0, help="Skip larger files; 0 means unlimited")
    ap.add_argument("--apply", action="store_true", help="Actually delete; default is dry-run")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--log-file")
    args = ap.parse_args()
    if min(args.age_days, args.pressure_age_days, args.critical_age_days) < 0: ap.error("age values must be non-negative")
    logging.basicConfig(filename=args.log_file, level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    roots = [Path(p).resolve() for p in (args.root or DEFAULT_ROOTS)]
    try: used = used_percent(roots[0] if roots[0].exists() else Path.home())
    except OSError as e: logging.error("Disk usage unavailable: %s", e); return 2
    age = effective_age(used, args.age_days, args.pressure_age_days, args.critical_age_days)
    patterns = [p.strip() for p in args.patterns.split(",") if p.strip()]
    found, deleted, reclaimed = [], 0, 0
    for p, size in candidates(roots, patterns, age, args.max_file_mb * 1024 * 1024):
        found.append({"path": str(p), "bytes": size})
        if args.apply:
            try: p.unlink(); deleted += 1; reclaimed += size; logging.info("Deleted %s (%d bytes)", p, size)
            except OSError as e: logging.error("Delete failed %s: %s", p, e)
    report = {"mode": "apply" if args.apply else "dry-run", "disk_used_percent": round(used, 2),
              "effective_min_age_days": age, "candidate_count": len(found),
              "deleted_count": deleted, "reclaimed_bytes": reclaimed, "candidates": found}
    print(json.dumps(report, indent=2) if args.json else
          f"Disk used: {used:.1f}% | age policy: {age} days | candidates: {len(found)} | deleted: {deleted} | reclaimed: {reclaimed} bytes\n" +
          "\n".join(f"  {x['path']} ({x['bytes']} bytes)" for x in found))
    return 0
if __name__ == "__main__": sys.exit(main())
