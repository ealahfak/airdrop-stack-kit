#!/usr/bin/env bash
# A1 behavior test: /api/aa/status must read the agent DB from HAT_AA_HOME,
# not ~/.airdrop-agent. The original bug threw no error — the UI just showed
# another host's home contents — so the only way to catch it: plant a unique
# value in a temp home and watch the number the API reports.
# Usage: bash scripts/test-aa-home-http.sh   (needs `npm run build` + .env.local)
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1

PORT=${PORT:-3213}
SENTINEL=7
tmp=$(mktemp -d); trap '[ -n "${PID:-}" ] && kill -TERM -- -"$PID" 2>/dev/null; rm -rf "$tmp"' EXIT
mkdir -p "$tmp/data"

python3 - "$tmp/data/state.sqlite3" "$SENTINEL" <<'PY'
import sqlite3, sys
db = sqlite3.connect(sys.argv[1])
db.execute("CREATE TABLE gates (id INTEGER PRIMARY KEY, status TEXT)")
db.executemany("INSERT INTO gates (status) VALUES ('pending')", [()] * int(sys.argv[2]))
db.commit()
PY

pin=$(grep '^APP_PIN=' .env.local | cut -d= -f2- | tr -d '"'"'"'')
cookie=$(python3 -c "import hashlib,sys;print(hashlib.sha256(('at:'+sys.argv[1]).encode()).hexdigest()[:32])" "$pin")

HAT_AA_HOME="$tmp" setsid npx next start -p "$PORT" >"$tmp/next.log" 2>&1 &
PID=$!
for _ in $(seq 30); do
  curl -sf -o /dev/null "localhost:$PORT/api/health" && break
  sleep 1
done

if ! kill -0 "$PID" 2>/dev/null; then echo "server failed to start (port $PORT in use?)"; tail -3 "$tmp/next.log"; exit 1; fi

body=$(curl -s --max-time 30 "localhost:$PORT/api/aa/status" -H "Cookie: at_auth=$cookie")
got=$(printf '%s' "$body" | python3 -c "import json,sys;print(json.load(sys.stdin).get('gates_pending'))" 2>/dev/null)

if [ "$got" = "$SENTINEL" ]; then
  echo "aa-home http OK (gates_pending=$got from HAT_AA_HOME)"
  exit 0
fi
echo "aa-home http FAILED — expected $SENTINEL, got '${got:-empty}' (route ignores HAT_AA_HOME)"
printf '%s\n' "$body" | head -c 300
exit 1
