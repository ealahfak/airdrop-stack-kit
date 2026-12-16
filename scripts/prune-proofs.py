#!/usr/bin/python3
"""Prune screenshot bukti aa yang sudah tua — ARSIP dulu, baru hapus.

`~/.airdrop-agent/proofs` tumbuh tanpa batas (801 file / 163 MB pada 3 Des 2026).
Skrip ini memindahkan PNG yang lebih tua dari `--days` ke satu tar.gz bertanggal,
memverifikasi isi arsip bisa dibaca, baru menghapus aslinya. Default = dry-run.

Pakai:
  scripts/prune-proofs.py                # lihat rencana
  scripts/prune-proofs.py --apply        # arsipkan + hapus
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
    print(f"proof total={len(total)} · lebih tua dari {a.days} hari={len(old)} ({human(bytes_old)})")
    if not old:
        print("tidak ada yang perlu diarsipkan")
        return 0
    if not a.apply:
        print("dry-run — tambah --apply untuk arsip+hapus")
        for p in old[:5]:
            print("  ", time.strftime("%Y-%m-%d", time.localtime(p.stat().st_mtime)), p.name)
        return 0

    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    out = ARCHIVE_DIR / f"proofs-{time.strftime('%Y%m%d-%H%M%S')}.tar.gz"
    with tarfile.open(out, "w:gz") as tf:
        for p in old:
            tf.add(p, arcname=p.name)

    # Verifikasi: arsip harus memuat SEMUA nama sebelum aslinya dihapus.
    with tarfile.open(out, "r:gz") as tf:
        names = {m.name for m in tf.getmembers() if m.isfile()}
    missing = [p.name for p in old if p.name not in names]
    if missing:
        print(f"BATAL: {len(missing)} file tidak masuk arsip, asli TIDAK dihapus", file=sys.stderr)
        return 1
    if not zipfile_ok(out):
        print("BATAL: arsip korup, asli TIDAK dihapus", file=sys.stderr)
        return 1

    for p in old:
        p.unlink()
    print(f"diarsipkan {len(old)} file ({human(bytes_old)}) → {out}")
    print(f"sisa proof: {len(list(PROOF_DIR.glob('*.png')))} file")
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
