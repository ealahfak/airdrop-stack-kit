#!/bin/bash
# hat-poll: trigger poll tracker v2 (Bearer). Sukses/sunyi, gagal = keluar output.
ENV=./.env.local
TOKEN=$(/usr/bin/python3 -c "import re;print(dict(re.findall(r'^([A-Z_]+)=(.*)$',open('$ENV').read(),re.M))['CRON_TOKEN'])")
# Token TIDAK boleh lewat argv (`-H "Bearer $TOKEN"` terlihat di `ps` untuk semua user).
# Kirim header lewat stdin config curl (`-K -`).
OUT=$(printf 'header = "Authorization: Bearer %s"\n' "$TOKEN" | curl -s -m 240 -X POST -K - http://127.0.0.1:3112/api/cron/poll)
RC=$?
if [ $RC -ne 0 ] || ! echo "$OUT" | grep -q '"ok":true'; then
  echo "🚨 hat-poll GAGAL (rc=$RC): $OUT"
  exit 1
fi
