#!/usr/bin/env bash
# hat-exec regression gate — run by cron BEFORE the real execution.
#
# Why it exists: the `test-exec-suite.py` suite (31 scenarios) is the only guard
# proving gate/lock/quota/workspace/verdict are still correct. If that suite is not
# run automatically, it just becomes an artifact that rots — a regression can land
# with nobody noticing until a production card does the wrong thing.
#
# Behavior: suite FAILS → hat-exec is NOT run, alarm to Telegram (cron
# forwards stdout), exit 1. Suite passes → hat-exec runs normally, output as-is.
set -uo pipefail

# install env (setup.sh) — without this cron falls back to the wrong $HOME/.airdrop-agent
[ -f ./.env.local ] && { set -a; . ./.env.local; set +a; }

REPO=${HAT_REPO:-.}
LIVE_EXEC=./scripts/hat-exec.py
SUITE="$REPO/scripts/test-exec-suite.py"
LOG_DIR=./data/cron/_gate
mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/exec-suite-$(date -u +%Y%m%d).log"

# --- F3 mutual exclusion: mode_state (7 Des) ------------------------------
# mode_state = source of truth. ONLY 'semi' allows hat-exec (the semi executor).
# 'auto' = the aa-autopilot driver owns it. 'standby'/'off' = no driver at all.
# P1 (7 Dec): previously only 'auto' was blocked → 'standby'/'off' still executed
# acc cards even though the UI said "nothing is running". Absent = standby (safe).
MODE=$(sqlite3 "$REPO/data/airdrop.db" "SELECT value FROM settings WHERE key='agent_mode'" 2>/dev/null || echo standby)
[ -z "$MODE" ] && MODE=standby
if [ "$MODE" != "semi" ]; then
  case "$MODE" in
    auto) MSG="Auto Pilot active — hat-exec (semi) locked out (mutual exclusion)." ;;
    standby) MSG="Standby mode — semi executor locked (nothing is running)." ;;
    off) MSG="OFF mode — semi executor locked." ;;
    *) MSG="Unknown mode '$MODE' — semi executor locked (fail-safe)." ;;
  esac
  echo "🔒 $MSG"
  exit 0
fi

# Drift gate: the suite tests the copy in REPO, cron runs the copy in
# ~/.hermes/scripts. If the two files differ, "passing" proves nothing
# about the code actually executed (this happened: repo 623 lines vs
# live 657 lines — 34 lines of fix were never tested).
DRIFT=0
for f in hat-exec.py hat_common.py aa-sync-runs.py; do
  if ! cmp -s "$REPO/scripts/$f" "./scripts/$f"; then
    echo "🚨 GATE hat-exec: $f repo != live — execution ABORTED."
    echo "  repo: $(md5sum "$REPO/scripts/$f" | cut -d" " -f1)"
    echo "  live: $(md5sum "./scripts/$f" | cut -d" " -f1)"
    DRIFT=1
  fi
done
if [ "$DRIFT" = "1" ]; then
  echo "  Sync first: cp ./scripts/<file> $REPO/scripts/<file>"
  exit 1
fi

# Gate A1: agent home location (aaHome helper + scripts honor HAT_AA_HOME).
# Cheap (~50 ms), runs every tick; falling back to hardcoded ~/.airdrop-agent = fail.
if ! bash ./scripts/audit-aa-home.sh; then
  echo "🚨 GATE aa-home FAILED — execution ABORTED."
  exit 1
fi

if [ ! -f "$SUITE" ]; then
  echo "🚨 GATE hat-exec: suite missing ($SUITE) — execution ABORTED."
  exit 1
fi

# Stamp: the suite (~9 minutes on /usr/bin/python3) is only re-run when the gate
# code changes. Previously every 15-minute tick ran the full suite → the 540 s
# suite timeout cancelled EVERY execution from 18:25 onward (10 Dec: LCAI did not run).
STAMP="$LOG_DIR/suite-stamp"
HASH=$(md5sum "$SUITE" "$REPO/scripts/hat-exec.py" "$REPO/scripts/hat_common.py" \
        "$REPO/scripts/aa-sync-runs.py" | md5sum | cut -d' ' -f1)
if [ "${HAT_GATE_FORCE:-0}" != "1" ] && [ -f "$STAMP" ] && [ "$(cat "$STAMP" 2>/dev/null)" = "$HASH" ]; then
  echo "[gate] gate code unchanged since the last pass — suite skipped"
else
  # The suite uses a copy DB + sandbox; safe to run while production is live.
  OUT=$(cd "$REPO" && timeout 900 /usr/bin/python3 "$SUITE" 2>&1)
  RC=$?
  printf '%s\n' "$OUT" >> "$LOG"
  if [ $RC -ne 0 ]; then
    # Alarm: show ONLY the failing lines, not dozens of full lines.
    echo "🚨 GATE hat-exec FAILED — execution ABORTED (production DB untouched)."
    printf '%s\n' "$OUT" | grep -E "^❌|→|Traceback|Error" | head -12
    echo "Log: $LOG"
    exit 1
  fi
  echo "$HASH" > "$STAMP"
fi

if [ "${HAT_GATE_ONLY:-0}" = "1" ]; then
  echo "GATE OK — test mode (HAT_GATE_ONLY=1), execution skipped."
  exit 0
fi

# Passed: run the real execution. Sandbox env is cleared so no
# HAT_* override leaks in from any shell.
# HAT_AA_BIN/HAT_AA_HOME are deliberately KEPT: setup.sh puts aa in agent/.venv/bin,
# not on PATH. They used to be unset as well → "verification failed" with no clear cause (A3).
unset HAT_DB HAT_AIRDROP_ROOT HAT_TEMPLATE_DIR HAT_QUEST_DIR HAT_PROOF_DIR HAT_KILL AA_STUB_MODE
cd "${REPO}" || exit 1
exec /usr/bin/python3 -u scripts/hat-exec.py
