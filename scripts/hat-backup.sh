#!/bin/bash
# Daily tracker v2 backup — sqlite backup API (consistent, WAL-safe), keep 7.
set -e
cd .
/usr/bin/python3 - << 'PY'
import sqlite3, glob, os
src = sqlite3.connect('data/airdrop.db')
today = __import__('datetime').date.today().isoformat()
dst_path = f'data/backups/hat-daily-{today}.db'
dst = sqlite3.connect(dst_path)
src.backup(dst); dst.close()
n_src = src.execute('SELECT COUNT(*) FROM opportunities').fetchone()[0]
src.close()
n_dst = sqlite3.connect(f'file:{dst_path}?mode=ro', uri=True).execute('SELECT COUNT(*) FROM opportunities').fetchone()[0]
assert n_src == n_dst, f'backup mismatch: {n_src} vs {n_dst}'
# retention: keep the 7 newest
backups = sorted(glob.glob('data/backups/hat-daily-*.db'))
for old in backups[:-7]:
    # sidecar -shm/-wal are dropped too: the retention glob only matches *.db, so
    # without this, orphan files pile up forever.
    for f in (old, old + "-shm", old + "-wal"):
        if os.path.exists(f):
            os.remove(f)
# health marker — hat-backup used to record no job_ok at all, so the digest always
# reported "never reported: backup" even though backup ran every 03:00.
w = sqlite3.connect('data/airdrop.db', timeout=10)
w.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('job_ok:backup',?)",
          (__import__('datetime').datetime.now(__import__('datetime').timezone.utc).isoformat(),))
w.commit(); w.close()
print(f'backup OK: {dst_path} ({n_dst} cards), total {min(len(backups),7)} kept')
PY
