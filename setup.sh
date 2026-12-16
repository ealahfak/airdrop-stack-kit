#!/usr/bin/env bash
# Combined installer: tracker (Next.js) + agent (Python) in one root.
# Idempotent. `./setup.sh --check` only verifies, changes nothing.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")" && pwd)
cd "$ROOT"
CHECK=0
[ "${1:-}" = "--check" ] && CHECK=1
AA_HOME="$ROOT/data/aa-home"
AA_BIN="$ROOT/agent/.venv/bin/aa"

ok() { echo "  ✓ $*"; }
bad() { echo "  ✗ $*"; FAIL=1; }
FAIL=0

say() { echo; echo "== $* =="; }

say "prerequisites"
command -v node >/dev/null && ok "node $(node -v)" || bad "node missing (need >=20)"
command -v npm  >/dev/null && ok "npm $(npm -v)"  || bad "npm missing"
command -v python3 >/dev/null && ok "python3 $(python3 -V 2>&1|awk '{print $2}')" || bad "python3 missing"
[ -d agent/aa ] && ok "agent/ present" || bad "agent/ missing — clone the full repo"

if [ "$CHECK" = "1" ]; then
  say "verify the install"
  [ -d node_modules ] && ok "node_modules" || bad "node_modules missing"
  [ -d .next ] && ok ".next (build)" || bad ".next missing — npm run build"
  [ -x "$AA_BIN" ] && ok "agent venv" || bad "agent/.venv/bin/aa missing — agent/install.sh"
  [ -f "$AA_HOME/.env" ] && ok "aa home ($AA_HOME/.env)" || bad "aa home not initialized"
  [ -f .env.local ] && ok ".env.local" || bad ".env.local missing"
  # Default secret + loose permissions = a public install anyone can open.
  perm() { stat -c %a "$1" 2>/dev/null || stat -f %Lp "$1" 2>/dev/null; }
  warn() { echo "  ⚠ $*"; }
  if [ -f .env.local ]; then
    grep -qE '^APP_PIN=(123456)?$' .env.local && bad "APP_PIN is still the example/empty value (setup.sh generates 6 random digits)"
    grep -qE '^CRON_TOKEN=(change-me.*)?$' .env.local && bad "CRON_TOKEN is still the sample/empty (setup.sh generates 32 random hex)"
    [ "$(perm .env.local)" = "600" ] || bad ".env.local permission $(perm .env.local) — needs 600"
    # Still the PIN setup generated? (compared via HASH, the PIN is never printed)
    if grep -q '^APP_PIN_AUTO_SHA=' .env.local; then
      AUTO_SHA=$(grep '^APP_PIN_AUTO_SHA=' .env.local | cut -d= -f2)
      CUR_SHA=$(python3 - .env.local <<'PY'
import hashlib, pathlib, re, sys
txt = pathlib.Path(sys.argv[1]).read_text()
m = re.search(r"(?m)^APP_PIN=(.*)$", txt)
print(hashlib.sha256((m.group(1) if m else "").strip().encode()).hexdigest()[:16])
PY
)
      [ "$AUTO_SHA" = "$CUR_SHA" ] && \
        warn "PIN is still the one setup.sh generated — CHANGE IT manually: edit APP_PIN in .env.local (see README §9)"
    fi
  fi
  for f in "$AA_HOME/.env" data/airdrop.db; do
    { [ -f "$f" ] && [ "$(perm "$f")" = "600" ]; } || [ ! -f "$f" ] || bad "$f permission $(perm "$f") — needs 600"
  done
  { [ -d data ] && [ "$(perm data)" = "700" ]; } || bad "data/ permission $(perm data) — needs 700"
  [ -f data/airdrop.db ] && ok "data/airdrop.db" || echo "  · data/airdrop.db is created when the server first runs"
  if [ -f data/airdrop.db ] && command -v sqlite3 >/dev/null; then
    # Two executor switches: standby mode OR exec_enabled=0 both make cron
    # exit rc=0 with no output. Show the state so it is not a riddle.
    M=$(sqlite3 data/airdrop.db "SELECT value FROM settings WHERE key='agent_mode'" 2>/dev/null)
    E=$(sqlite3 data/airdrop.db "SELECT value FROM settings WHERE key='exec_enabled'" 2>/dev/null)
    echo "  · executor: mode=${M:-unset} exec_enabled=${E:-unset} (needs semi + 1, see README §5)"
  fi
  [ "$FAIL" = "0" ] && { echo; echo "SIAP."; exit 0; } || { echo; echo "BELUM SIAP — see the ✗ lines above."; exit 1; }
fi

say "tracker: dependency + build"
[ -f package-lock.json ] && npm ci --silent || npm install --silent
# One process creates the DB schema first: Next page-data collection runs in parallel
# and used to fail ("Failed to collect page data") when several workers made the DB at once.
npx tsx -e 'import("./src/lib/db").then(()=>process.exit(0)).catch(e=>{console.error(e);process.exit(1)})' \
  >/dev/null 2>&1 && echo "  ✓ data/airdrop.db schema created" || echo "  · DB schema is created at build/run"
npm run build

say "agent: venv + deps"
if [ -x "$AA_BIN" ]; then ok "venv already there — skipping install.sh"; else
  ( cd agent && AIRDROP_HOME="$AA_HOME" ./install.sh --no-browser )
fi

say "agent: init home"
if [ -f "$AA_HOME/.env" ]; then ok "already initialized — skipping"; else
  AIRDROP_HOME="$AA_HOME" "$AA_BIN" init --random-vault-password
fi

# Without vendor/wallet-management the WM path (aa default) has no wrapper and
# EVERY wallet operation fails closed. This kit does not bundle wallet-management,
# so set the internal aa vault to make a fresh install usable right away.
if [ ! -d vendor/wallet-management ] && ! grep -q '^AA_WALLET_MODE=' "$AA_HOME/.env" 2>/dev/null; then
  printf '\n# Kit without the wallet-management wrapper -> internal aa vault\nAA_WALLET_MODE=internal\n' >> "$AA_HOME/.env"
  ok "AA_WALLET_MODE=internal written to data/aa-home/.env"
fi

say "wiring env"
if [ ! -f .env.local ]; then
  cp .env.example .env.local
  # Default credentials in .env.example = an open door on a public install. Generate
  # random ones while copying; `--check` refuses while the value is still the sample/empty.
  PIN=$(python3 -c 'import secrets; print(f"{secrets.randbelow(10**6):06d}")')
  TOK=$(openssl rand -hex 32)
  python3 - "$ROOT/.env.local" "$PIN" "$TOK" <<'PY'
import hashlib, pathlib, sys
p = pathlib.Path(sys.argv[1])
pin = sys.argv[2]
# Trace "PIN is still the setup one": store its HASH (not the PIN), so
# `--check` can warn without ever storing/printing the PIN.
mark = f"APP_PIN_AUTO_SHA={hashlib.sha256(pin.encode()).hexdigest()[:16]}"
out, seen = [], False
for line in p.read_text().splitlines():
    k = line.split("=", 1)[0].strip()
    if k == "APP_PIN":
        line = f"APP_PIN={pin}"
    elif k == "CRON_TOKEN":
        line = f"CRON_TOKEN={sys.argv[3]}"
    elif k == "APP_PIN_AUTO_SHA":
        line, seen = mark, True
    out.append(line)
if not seen:
    out.append(mark)
p.write_text("\n".join(out) + "\n")
PY
  ok ".env.local created from .env.example — APP_PIN + CRON_TOKEN randomized"
  echo "  ⚠ The PIN above was generated automatically — CHANGE IT manually before use (APP_PIN in .env.local)."
fi
chmod 600 .env.local
chmod 700 data 2>/dev/null || true
{ [ -f data/airdrop.db ] && chmod 600 data/airdrop.db; } || true
{ [ -f "$AA_HOME/.env" ] && chmod 600 "$AA_HOME/.env"; } || true
python3 - "$ROOT" <<'PY'
import pathlib, sys
root = pathlib.Path(sys.argv[1]); p = root/".env.local"
env = {"HAT_AA_CWD": str(root/"agent"),
       "HAT_AA_BIN": str(root/"agent/.venv/bin/aa"),
       "HAT_AA_CF_BIN": str(root/"agent/.venv-cf/bin/python"),
       "HAT_AA_HOME": str(root/"data/aa-home"),
       "HAT_DB": str(root/"data/airdrop.db"),
       "HAT_PROOF_DIR": str(root/"data/aa-home/proofs")}
lines = p.read_text().splitlines()
# .env.example already carries the HAT_* keys with EMPTY values — it used to fill only
# keys that were missing, so empty values stayed empty and the UI fell back to "" (aa/status
# answers null, exec/validate "verification failed"). Refill empty keys too.
out, seen = [], set()
for l in lines:
    if "=" in l and not l.lstrip().startswith("#"):
        k = l.split("=", 1)[0].strip()
        if k in env:
            out.append(f"{k}={env[k]}"); seen.add(k); continue
    out.append(l)
add = [f"{k}={v}" for k, v in env.items() if k not in seen]
if add:
    out += ([""] if out else []) + ["# --- combined paths (generated by setup.sh) ---"] + add
p.write_text("\n".join(out) + "\n")
print("  ✓ " + f"{len(env)} HAT_* vars written/updated in .env.local")
PY

say "done"
# Quoted heredoc: the block contains backticks (`npm start`) — unquoted, bash would
# run them as command substitution and hang the installer on a real npm server.
cat <<'MSG'
Run:
  npm start -- -p 3112           # tracker on :3112 (bare `npm start` uses :3000)
  agent/.venv/bin/aa doctor      # check the agent
Manual follow-up:
  - fill .env.local: APP_PIN, CRON_TOKEN, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
  - fill data/aa-home/.env: TG_REPORT_BOT_TOKEN, TG_OWNER_USER_ID, GATE_VIA_REPORT=1
  - schedule: poll 5m / exec 15m / research 30m (cron or systemd timer)
Check any time: ./setup.sh --check

!! THE PIN MUST BE CHANGED MANUALLY
   setup.sh generates a random 6-digit PIN so no default can be guessed.
   That is not enough: change it yourself before the tracker is used / exposed.
     nano .env.local      → APP_PIN=<your chosen pin>
   While the PIN is still the one setup made, `./setup.sh --check` keeps showing
   a warning (compared through the APP_PIN_AUTO_SHA hash — the PIN is never printed).
MSG
