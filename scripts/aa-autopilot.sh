#!/usr/bin/env bash
# aa-autopilot.sh — cron driver for AUTO mode (F3/F5). Only runs when mode_state=auto.
# Guards: 1) mode_state=auto; 2) autopilot.lock aa (flock); 3) silent when clean.
# Mutual exclusion: in auto mode, hat-exec-gated.sh EXITS (its own mode_state guard),
# so the two drivers never collide. Zero output = zero notifications (aa-quest-reap pattern).
# F5 (7 Dec): after the tick, sync auto results → Garapan cards via aa-sync-runs.py
# (only runs with status=done + verified create/close a card — a real verdict, not an exit).
set -uo pipefail

# install env (setup.sh) — without this cron falls back to the wrong $HOME/.airdrop-agent
[ -f ./.env.local ] && { set -a; . ./.env.local; set +a; }

TRACKER=.
DB="$TRACKER/data/airdrop.db"
AA_BIN=aa
SYNC=./scripts/aa-sync-runs.py

# Drift guard (7 Dec): cron calls the live copy in ~/.hermes/scripts; if it differs
# from the repo, a run that "passes" proves nothing about the code that actually ran.
# (Bug#1: the live aa-sync-runs.py lagged behind the radar-* filter until today.)
for f in aa-sync-runs.py; do
  if ! cmp -s "$TRACKER/scripts/$f" "./scripts/$f"; then
    echo "🚨 aa-autopilot: $f repo != live — tick ABORTED (sync: cp $TRACKER/scripts/$f ./scripts/$f)"
    exit 1
  fi
done

TICK_LOG=./data/cron/_aa-auto
mkdir -p "$TICK_LOG"
LOG="$TICK_LOG/aautopilot-$(date -u +%Y%m%d).log"

# F5b (7 Dec): sync tracker settings aa_llm_* → ~/.airdrop-agent/.env (GRIND_LLM_*).
# Always runs (not only in auto mode) — AA LLM follows the Settings choice without needing auto mode.
python3 ./scripts/hat-aa-env-sync.py >/dev/null 2>&1 || echo "⚠️ hat-aa-env-sync failed"

mode=$(sqlite3 "$DB" "SELECT value FROM settings WHERE key='agent_mode'" 2>/dev/null || echo standby)
[ -z "$mode" ] && mode=standby
if [ "$mode" != "auto" ]; then
  exit 0
fi

# Lock: check that plan works first (no identity / KILL → report it, so it stays visible).
if ! "$AA_BIN" autopilot plan >/dev/null 2>&1; then
  echo "⚠️ aa autopilot plan failed (auto mode active but plan errored)"
  exit 1
fi

# Real tick — one round. Output is summarized.
RC=0
OUT=$( ( "$AA_BIN" autopilot tick 2>&1 || true ) | tee -a "$LOG" )
RC=${PIPESTATUS[0]}
RC=${RC:-0}

# F5 — sync auto results → cards. Silent when nothing synced (don't be noisy).
# Don't use `|| true` in the pipeline: aa-sync failures must stay visible (honest SYNC_RC).
SYNC_TMP=$(mktemp)
python3 "$SYNC" > "$SYNC_TMP" 2>&1
SYNC_RC=$?
SYNC_OUT=$(tail -5 "$SYNC_TMP")
rm -f "$SYNC_TMP"

ACTIONS=$(printf '%s\n' "$OUT" | grep -E "quest |radar |follow |warm |daily |faucet |KILL|Denied|error" | head -10)
if [ -z "$ACTIONS" ] && [ $RC -eq 0 ] && [ -z "$SYNC_OUT" ]; then
  exit 0   # clean → silent
fi
echo "[aa-auto tick rc=$RC]"
printf '%s\n' "$ACTIONS"
[ -n "$SYNC_OUT" ] && { echo "[aa-auto sync rc=$SYNC_RC]"; printf '%s\n' "$SYNC_OUT"; }
exit $RC
