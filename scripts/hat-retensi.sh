#!/bin/bash
# hat-retensi: trigger tracker v2 retention (Bearer). Success/silent, failure = print output.
ENV=./.env.local
TOKEN=$(/usr/bin/python3 -c "import re;print(dict(re.findall(r'^([A-Z_]+)=(.*)$',open('$ENV').read(),re.M))['CRON_TOKEN'])")
OUT=$(curl -s -m 60 -X POST -H "Authorization: Bearer $TOKEN" http://127.0.0.1:3112/api/cron/retensi)
RC=$?
if [ $RC -ne 0 ] || ! echo "$OUT" | grep -q '"ok":true'; then
  echo "🚨 hat-retensi FAILED (rc=$RC): $OUT"
  exit 1
fi
