#!/usr/bin/env bash
# aa-autopilot.sh — cron driver mode AUTO (F3/F5). Hanya jalan kalau mode_state=auto.
# Guard: 1) mode_state=auto; 2) autopilot.lock aa (flock); 3) silent saat bersih.
# Mutual exclusion: saat mode auto, hat-exec-gated.sh KELUAR (guard mode_state-nya),
# jadi tidak ada tabrakan dua driver. Nol output = nol notif (pola aa-quest-reap).
# F5 (7 Des): setelah tick, sinkron hasil auto → kartu Garapan lewat aa-sync-runs.py
# (hanya run status=done + verified yang bikin/menutup kartu — verdict nyata, bukan exit).
set -uo pipefail

# env instalasi (setup.sh) — tanpa ini cron jatuh ke $HOME/.airdrop-agent yang salah
[ -f ./.env.local ] && { set -a; . ./.env.local; set +a; }

TRACKER=.
DB="$TRACKER/data/airdrop.db"
AA_BIN=aa
SYNC=./scripts/aa-sync-runs.py

# Drift-guard (7 Des): cron memanggil salinan live ~/.hermes/scripts; kalau beda
# dari repo, run yang "lolos" tidak membuktikan apa-apa soal kode yang jalan.
# (Bug#1: aa-sync-runs.py live ketinggalan filter radar-* sampai hari ini.)
for f in aa-sync-runs.py; do
  if ! cmp -s "$TRACKER/scripts/$f" "./scripts/$f"; then
    echo "🚨 aa-autopilot: $f repo != live — tick DIBATALKAN (sinkron: cp $TRACKER/scripts/$f ./scripts/$f)"
    exit 1
  fi
done

TICK_LOG=./data/cron/_aa-auto
mkdir -p "$TICK_LOG"
LOG="$TICK_LOG/aautopilot-$(date -u +%Y%m%d).log"

# F5b (7 Des): sinkron setting tracker aa_llm_* → ~/.airdrop-agent/.env (GRIND_LLM_*).
# Selalu jalan (bukan hanya mode auto) — LLM AA ikut pilihan Setelan tanpa perlu mode auto.
python3 ./scripts/hat-aa-env-sync.py >/dev/null 2>&1 || echo "⚠️ hat-aa-env-sync gagal"

mode=$(sqlite3 "$DB" "SELECT value FROM settings WHERE key='agent_mode'" 2>/dev/null || echo standby)
[ -z "$mode" ] && mode=standby
if [ "$mode" != "auto" ]; then
  exit 0
fi

# Lock: cek bisa plan dulu (no identity / KILL → lapor, biar terlihat).
if ! "$AA_BIN" autopilot plan >/dev/null 2>&1; then
  echo "⚠️ aa autopilot plan gagal (mode auto aktif tapi plan error)"
  exit 1
fi

# Tick nyata — satu putaran. Output diringkas.
RC=0
OUT=$( ( "$AA_BIN" autopilot tick 2>&1 || true ) | tee -a "$LOG" )
RC=${PIPESTATUS[0]}
RC=${RC:-0}

# F5 — sinkron hasil auto → kartu. Sunyi kalau nol sync (jangan riuh).
# Jangan pakai `|| true` di pipeline: kegagalan aa-sync harus kelihatan (SYNC_RC jujur).
SYNC_TMP=$(mktemp)
python3 "$SYNC" > "$SYNC_TMP" 2>&1
SYNC_RC=$?
SYNC_OUT=$(tail -5 "$SYNC_TMP")
rm -f "$SYNC_TMP"

ACTIONS=$(printf '%s\n' "$OUT" | grep -E "quest |radar |follow |warm |daily |faucet |KILL|Denied|error" | head -10)
if [ -z "$ACTIONS" ] && [ $RC -eq 0 ] && [ -z "$SYNC_OUT" ]; then
  exit 0   # bersih → sunyi
fi
echo "[aa-auto tick rc=$RC]"
printf '%s\n' "$ACTIONS"
[ -n "$SYNC_OUT" ] && { echo "[aa-auto sync rc=$SYNC_RC]"; printf '%s\n' "$SYNC_OUT"; }
exit $RC
