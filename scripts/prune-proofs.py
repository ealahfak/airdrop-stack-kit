#!/usr/bin/python3
"""Prune old aa proof screenshots — ARCHIVE first, delete later.

`~/.airdrop-agent/proofs` grows without bound (801 files / 163 MB on 3 Dec 2026).
This script moves PNGs older than `--days` into a single dated tar.gz,
verifies the archive contents are readable, and only then deletes the originals.
Default = dry-run.

Usage:
  scripts/prune-proofs.py                # see the plan
  scripts/prune-proofs.py --apply        # archive + delete
  scripts/prune-proofs.py --days 3 --apply
"""
import argparse
import os
import sys
import tarfile
import time
import zlib
from pathlib import Path

PROOF_DIR = Path(os.environ.get("HAT_PROOF_DIR", "./data/aa-home/proofs"))
ARCHIVE_DIR = Path(os.environ.get("HAT_PROOF_ARCHIVE", "./data/aa-home/proofs-archive"))


def human(n: int) -> str:
    return f"{n / 1024 / 1024:.1f} MB" if n >= 1024 * 1024 else f"{n / 1024:.0f} KB"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()

    cutoff = time.time() - a.days * 86400
    old = sorted(p for p in PROOF_DIR.glob("*.png") if p.stat().st_mtime < cutoff)
    total = list(PROOF_DIR.glob("*.png"))
    bytes_old = sum(p.stat().st_size for p in old)
    print(f"proof total={len(total)} · older than {a.days} days={len(old)} ({human(bytes_old)})")
    if not old:
        print("nothing to archive")
        return 0
    if not a.apply:
        print("dry-run — add --apply to archive+delete")
        for p in old[:5]:
            print("  ", time.strftime("%Y-%m-%d", time.localtime(p.stat().st_mtime)), p.name)
        return 0

    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    out = ARCHIVE_DIR / f"proofs-{time.strftime('%Y%m%d-%H%M%S')}.tar.gz"
    with tarfile.open(out, "w:gz") as tf:
        for p in old:
            tf.add(p, arcname=p.name)

    # Verify: the archive must contain EVERY name before the originals are deleted.
    with tarfile.open(out, "r:gz") as tf:
        names = {m.name for m in tf.getmembers() if m.isfile()}
    missing = [p.name for p in old if p.name not in names]
    if missing:
        print(f"CANCELLED: {len(missing)} files missing from the archive, originals NOT deleted", file=sys.stderr)
        return 1
    if not zipfile_ok(out):
        print("CANCELLED: corrupt archive, originals NOT deleted", file=sys.stderr)
        return 1

    for p in old:
        p.unlink()
    print(f"archived {len(old)} files ({human(bytes_old)}) → {out}")
    print(f"proofs left: {len(list(PROOF_DIR.glob('*.png')))} files")
    return 0


def zipfile_ok(path: Path) -> bool:
    try:
        with tarfile.open(path, "r:gz") as tf:
            tf.getmembers()
        return True
    except (tarfile.TarError, zlib.error, OSError):
        return False


if __name__ == "__main__":
    sys.exit(main())
