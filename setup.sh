#!/usr/bin/env bash
# Installer gabungan: tracker (Next.js) + agent (Python) satu root.
# Idempoten. `./setup.sh --check` hanya memverifikasi, tidak mengubah apa pun.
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

say "prasyarat"
command -v node >/dev/null && ok "node $(node -v)" || bad "node tidak ada (butuh >=20)"
command -v npm  >/dev/null && ok "npm $(npm -v)"  || bad "npm tidak ada"
command -v python3 >/dev/null && ok "python3 $(python3 -V 2>&1|awk '{print $2}')" || bad "python3 tidak ada"
[ -d agent/aa ] && ok "agent/ ada" || bad "agent/ tidak ada — clone repo lengkap"

if [ "$CHECK" = "1" ]; then
  say "verifikasi hasil instalasi"
  [ -d node_modules ] && ok "node_modules" || bad "node_modules belum ada"
  [ -d .next ] && ok ".next (build)" || bad ".next belum ada — npm run build"
  [ -x "$AA_BIN" ] && ok "agent venv" || bad "agent/.venv/bin/aa belum ada — agent/install.sh"
  [ -f "$AA_HOME/.env" ] && ok "aa home ($AA_HOME/.env)" || bad "aa home belum di-init"
  [ -f .env.local ] && ok ".env.local" || bad ".env.local belum ada"
  # Rahasia default + permission longgar = instalasi publik yang bisa dibuka siapa pun.
  perm() { stat -c %a "$1" 2>/dev/null || stat -f %Lp "$1" 2>/dev/null; }
  warn() { echo "  ⚠ $*"; }
  if [ -f .env.local ]; then
    grep -qE '^APP_PIN=(123456)?$' .env.local && bad "APP_PIN masih contoh/kosong (setup.sh membuat 6 digit acak)"
    grep -qE '^CRON_TOKEN=(change-me.*)?$' .env.local && bad "CRON_TOKEN masih contoh/kosong (setup.sh membuat 32 hex acak)"
    [ "$(perm .env.local)" = "600" ] || bad ".env.local permission $(perm .env.local) — butuh 600"
    # PIN masih PIN hasil setup? (dibandingkan lewat HASH, PIN tidak pernah dicetak)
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
        warn "PIN masih PIN yang dibuat setup.sh — WAJIB diganti manual: edit APP_PIN di .env.local (lihat README §9)"
    fi
  fi
  for f in "$AA_HOME/.env" data/airdrop.db; do
    { [ -f "$f" ] && [ "$(perm "$f")" = "600" ]; } || [ ! -f "$f" ] || bad "$f permission $(perm "$f") — butuh 600"
  done
  { [ -d data ] && [ "$(perm data)" = "700" ]; } || bad "data/ permission $(perm data) — butuh 700"
  [ -f data/airdrop.db ] && ok "data/airdrop.db" || echo "  · data/airdrop.db dibuat saat server pertama jalan"
  if [ -f data/airdrop.db ] && command -v sqlite3 >/dev/null; then
    # Dua saklar eksekutor: mode standby ATAU exec_enabled=0 sama-sama membuat cron
    # keluar rc=0 tanpa output. Tampilkan keadaannya supaya tidak jadi teka-teki.
    M=$(sqlite3 data/airdrop.db "SELECT value FROM settings WHERE key='agent_mode'" 2>/dev/null)
    E=$(sqlite3 data/airdrop.db "SELECT value FROM settings WHERE key='exec_enabled'" 2>/dev/null)
    echo "  · eksekutor: mode=${M:-belum diset} exec_enabled=${E:-belum diset} (butuh semi + 1, lihat README §5)"
  fi
  [ "$FAIL" = "0" ] && { echo; echo "SIAP."; exit 0; } || { echo; echo "BELUM SIAP — lihat baris ✗ di atas."; exit 1; }
fi

say "tracker: dependency + build"
[ -f package-lock.json ] && npm ci --silent || npm install --silent
# Skema DB dibuat oleh SATU proses dulu: page-data collection Next jalan paralel dan
# pernah gagal ("Failed to collect page data") saat beberapa worker membuat DB bersamaan.
npx tsx -e 'import("./src/lib/db").then(()=>process.exit(0)).catch(e=>{console.error(e);process.exit(1)})' \
  >/dev/null 2>&1 && echo "  ✓ skema data/airdrop.db dibuat" || echo "  · skema DB dibuat saat build/run"
npm run build

say "agent: venv + deps"
if [ -x "$AA_BIN" ]; then ok "venv sudah ada — lewati install.sh"; else
  ( cd agent && AIRDROP_HOME="$AA_HOME" ./install.sh --no-browser )
fi

say "agent: init home"
if [ -f "$AA_HOME/.env" ]; then ok "sudah di-init — lewati"; else
  AIRDROP_HOME="$AA_HOME" "$AA_BIN" init --random-vault-password
fi

# Tanpa vendor/wallet-management, jalur WM (default aa) tidak punya wrapper dan
# SETIAP operasi wallet gagal-closed. Kit ini tidak mem-bundle wallet-management →
# set vault internal aa supaya instalasi baru langsung bisa dipakai.
if [ ! -d vendor/wallet-management ] && ! grep -q '^AA_WALLET_MODE=' "$AA_HOME/.env" 2>/dev/null; then
  printf '\n# Kit tanpa wrapper wallet-management -> vault internal aa\nAA_WALLET_MODE=internal\n' >> "$AA_HOME/.env"
  ok "AA_WALLET_MODE=internal ditulis ke data/aa-home/.env"
fi

say "env penghubung"
if [ ! -f .env.local ]; then
  cp .env.example .env.local
  # Kredensial default di .env.example = pintu terbuka di instalasi publik. Buat
  # acak saat menyalin; `--check` menolak kalau nilainya masih contoh/kosong.
  PIN=$(python3 -c 'import secrets; print(f"{secrets.randbelow(10**6):06d}")')
  TOK=$(openssl rand -hex 32)
  python3 - "$ROOT/.env.local" "$PIN" "$TOK" <<'PY'
import hashlib, pathlib, sys
p = pathlib.Path(sys.argv[1])
pin = sys.argv[2]
# Jejak "PIN masih yang dibuat setup": simpan HASH-nya (bukan PIN-nya), supaya
# `--check` bisa memperingatkan tanpa pernah menyimpan/print PIN.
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
  ok ".env.local dibuat dari .env.example — APP_PIN + CRON_TOKEN diacak"
  echo "  ⚠ PIN di atas dibuat otomatis — WAJIB diganti manual sebelum dipakai (APP_PIN di .env.local)."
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
# .env.example sudah memuat kunci HAT_* dengan nilai KOSONG — dulu hanya kunci yang
# belum ada yang diisi, jadi nilai kosong tetap kosong dan UI jatuh ke "" (aa/status
# balas null, exec/validate "gagal verifikasi"). Isi ulang kunci kosong juga.
out, seen = [], set()
for l in lines:
    if "=" in l and not l.lstrip().startswith("#"):
        k = l.split("=", 1)[0].strip()
        if k in env:
            out.append(f"{k}={env[k]}"); seen.add(k); continue
    out.append(l)
add = [f"{k}={v}" for k, v in env.items() if k not in seen]
if add:
    out += ([""] if out else []) + ["# --- jalur gabungan (dibuat setup.sh) ---"] + add
p.write_text("\n".join(out) + "\n")
print("  ✓ " + f"{len(env)} var HAT_* ditulis/diperbarui di .env.local")
PY

say "selesai"
cat <<MSG
Jalankan:
  npm start                      # tracker di :3000 (atau npm run dev)
  agent/.venv/bin/aa doctor      # cek agent
Lanjutan manual:
  - isi .env.local: APP_PIN, CRON_TOKEN, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
  - isi data/aa-home/.env: TG_REPORT_BOT_TOKEN, TG_OWNER_USER_ID, GATE_VIA_REPORT=1
  - jadwal: poll 5m / exec 15m / research 30m (cron atau systemd timer)
Periksa kapan saja: ./setup.sh --check

!! PIN WAJIB DIGANTI MANUAL
   setup.sh membuat PIN 6 digit acak supaya tidak ada default yang bisa ditebak.
   Itu belum cukup: ganti sendiri sebelum tracker dipakai / dibuka dari luar.
     nano .env.local      → APP_PIN=<pin pilihan Anda>
   Selama PIN masih PIN buatan setup, `./setup.sh --check` terus menampilkan
   peringatan (dibandingkan lewat hash APP_PIN_AUTO_SHA — PIN tidak pernah dicetak).
MSG
