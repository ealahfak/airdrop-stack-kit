#!/usr/bin/env bash
# Gate regresi hat-exec — dijalankan cron SEBELUM eksekusi nyata.
#
# Kenapa ada: suite `test-exec-suite.py` (31 skenario) adalah satu-satunya penjaga
# yang membuktikan gate/lock/kuota/workspace/verdict masih benar. Kalau suite itu tidak
# dijalankan otomatis, ia hanya jadi artefak yang membusuk — regresi bisa masuk
# tanpa ada yang tahu sampai kartu produksi salah jalan.
#
# Perilaku: suite GAGAL → hat-exec TIDAK dijalankan, alarm ke Telegram (cron
# meneruskan stdout), exit 1. Suite lolos → hat-exec jalan normal, output apa adanya.
set -uo pipefail

# env instalasi (setup.sh) — tanpa ini cron jatuh ke $HOME/.airdrop-agent yang salah
[ -f ./.env.local ] && { set -a; . ./.env.local; set +a; }

REPO=${HAT_REPO:-.}
LIVE_EXEC=./scripts/hat-exec.py
SUITE="$REPO/scripts/test-exec-suite.py"
LOG_DIR=./data/cron/_gate
mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/exec-suite-$(date -u +%Y%m%d).log"

# --- F3 mutual exclusion: mode_state (7 Des) ------------------------------
# mode_state = sumber kebenaran. HANYA 'semi' yang mengizinkan hat-exec (executor
# semi). 'auto' = driver aa-autopilot yang pegang. 'standby'/'off' = nol driver.
# P1 (7 Des): dulu cuma 'auto' yang diblokir → 'standby'/'off' tetap mengeksekusi
# kartu acc padahal UI bilang "tidak ada yang berjalan". Absent = standby (aman).
MODE=$(sqlite3 "$REPO/data/airdrop.db" "SELECT value FROM settings WHERE key='agent_mode'" 2>/dev/null || echo standby)
[ -z "$MODE" ] && MODE=standby
if [ "$MODE" != "semi" ]; then
  case "$MODE" in
    auto) MSG="Auto Pilot aktif — hat-exec (semi) terkunci keluar (mutual exclusion)." ;;
    standby) MSG="Mode Standby — executor semi terkunci (tidak ada yang berjalan)." ;;
    off) MSG="Mode OFF — executor semi terkunci." ;;
    *) MSG="Mode '$MODE' tidak dikenal — executor semi terkunci (fail-safe)." ;;
  esac
  echo "🔒 $MSG"
  exit 0
fi

# Gate drift: suite menguji salinan di REPO, cron menjalankan salinan di
# ~/.hermes/scripts. Kalau dua file beda, "lolos" tidak membuktikan apa pun
# tentang kode yang benar-benar dieksekusi (pernah terjadi: repo 623 baris vs
# live 657 baris — 34 baris fix tidak pernah diuji).
DRIFT=0
for f in hat-exec.py hat_common.py aa-sync-runs.py; do
  if ! cmp -s "$REPO/scripts/$f" "./scripts/$f"; then
    echo "🚨 GATE hat-exec: $f repo != live — eksekusi DIBATALKAN."
    echo "  repo: $(md5sum "$REPO/scripts/$f" | cut -d" " -f1)"
    echo "  live: $(md5sum "./scripts/$f" | cut -d" " -f1)"
    DRIFT=1
  fi
done
if [ "$DRIFT" = "1" ]; then
  echo "  Sinkron dulu: cp ./scripts/<file> $REPO/scripts/<file>"
  exit 1
fi

# Gate A1: lokasi home agent (helper aaHome + script hormati HAT_AA_HOME).
# Murah (~50 ms), jalan tiap tick; balik ke hardcode ~/.airdrop-agent = gagal.
if ! bash ./scripts/audit-aa-home.sh; then
  echo "🚨 GATE aa-home GAGAL — eksekusi DIBATALKAN."
  exit 1
fi

if [ ! -f "$SUITE" ]; then
  echo "🚨 GATE hat-exec: suite tidak ada ($SUITE) — eksekusi DIBATALKAN."
  exit 1
fi

# Stamp: suite (~9 menit di /usr/bin/python3) hanya dijalankan ulang kalau kode
# gate berubah. Dulu tiap tick 15 menit menjalankan suite penuh → suite timeout
# 540 s membuat SEMUA eksekusi dibatalkan sejak 18:25 (10 Des: LCAI tak jalan).
STAMP="$LOG_DIR/suite-stamp"
HASH=$(md5sum "$SUITE" "$REPO/scripts/hat-exec.py" "$REPO/scripts/hat_common.py" \
        "$REPO/scripts/aa-sync-runs.py" | md5sum | cut -d' ' -f1)
if [ "${HAT_GATE_FORCE:-0}" != "1" ] && [ -f "$STAMP" ] && [ "$(cat "$STAMP" 2>/dev/null)" = "$HASH" ]; then
  echo "[gate] kode gate tidak berubah sejak lolos terakhir — suite dilewati"
else
  # Suite memakai DB salinan + sandbox; aman dijalankan saat produksi hidup.
  OUT=$(cd "$REPO" && timeout 900 /usr/bin/python3 "$SUITE" 2>&1)
  RC=$?
  printf '%s\n' "$OUT" >> "$LOG"
  if [ $RC -ne 0 ]; then
    # Alarm: tampilkan HANYA baris gagal, bukan puluhan baris penuh.
    echo "🚨 GATE hat-exec GAGAL — eksekusi DIBATALKAN (DB produksi tidak disentuh)."
    printf '%s\n' "$OUT" | grep -E "^❌|→|Traceback|Error" | head -12
    echo "Log: $LOG"
    exit 1
  fi
  echo "$HASH" > "$STAMP"
fi

if [ "${HAT_GATE_ONLY:-0}" = "1" ]; then
  echo "GATE OK — mode uji (HAT_GATE_ONLY=1), eksekusi dilewati."
  exit 0
fi

# Lolos: jalankan eksekusi nyata. Env sandbox dibersihkan supaya tidak ada
# override HAT_* yang bocor dari shell mana pun.
# HAT_AA_BIN/HAT_AA_HOME sengaja DIPERTAHANKAN: setup.sh menaruh aa di agent/.venv/bin,
# bukan di PATH. Dulu ikut di-unset → "gagal verifikasi" tanpa sebab jelas (A3).
unset HAT_DB HAT_AIRDROP_ROOT HAT_TEMPLATE_DIR HAT_QUEST_DIR HAT_PROOF_DIR HAT_KILL AA_STUB_MODE
cd "${REPO}" || exit 1
exec /usr/bin/python3 -u scripts/hat-exec.py
