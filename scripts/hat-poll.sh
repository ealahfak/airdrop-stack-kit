#!/bin/bash
# hat-poll: trigger tracker v2 poll (Bearer). Success/silent, failure = print output.
ENV=./.env.local
TOKEN=$(/usr/bin/python3 -c "import re;print(dict(re.findall(r'^([A-Z_]+)=(.*)$',open('$ENV').read(),re.M))['CRON_TOKEN'])")
# The token must NOT go through argv (`-H "Bearer $TOKEN"` is visible in `ps` to every user).
# Send the header via the curl config on stdin (`-K -`).
OUT=$(printf 'header = "Authorization: Bearer %s"\n' "$TOKEN" | curl -s -m 240 -X POST -K - http://127.0.0.1:3112/api/cron/poll)
RC=$?
if [ $RC -ne 0 ] || ! echo "$OUT" | grep -q '"ok":true'; then
  echo "🚨 hat-poll FAILED (rc=$RC): $OUT"
  exit 1
fi
