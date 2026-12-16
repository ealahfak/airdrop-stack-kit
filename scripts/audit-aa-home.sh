#!/usr/bin/env bash
# Gate lokasi home agent. Jalankan tiap tick executor (hat-exec-gated.sh) + manual.
# Gagal = ada route/script yang kembali hardcode ~/.airdrop-agent, sehingga instalasi
# yang dipasang di data/aa-home (setup.sh) menampilkan identity dari home host lain (A1).
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
fail=0
note() { printf '  ✗ %s\n' "$*"; fail=1; }

# 1. Satu-satunya tempat boleh menulis ~/.airdrop-agent = src/lib/aaHome.ts (default fallback).
bad=$(grep -rn '\.airdrop-agent' src --include='*.ts' --include='*.tsx' \
      | grep -v '^src/lib/aaHome.ts:' | grep -vE '^\S+:[0-9]+:\s*(//|\*)' || true)
[ -n "$bad" ] && { note "hardcode .airdrop-agent di src (pakai @/lib/aaHome):"; printf '%s\n' "$bad"; }

# 2. Helper wajib membaca env installer.
grep -q 'HAT_AA_HOME' src/lib/aaHome.ts || note "aaHome.ts tidak membaca HAT_AA_HOME"

# 3. Script cron wajib ikut HAT_AA_HOME (kalau tidak, instalasi bersih pakai home host).
grep -q 'HAT_AA_HOME' scripts/aa-sync-runs.py || note "aa-sync-runs.py abaikan HAT_AA_HOME"
# Uji perilaku, bukan grep: QUEST_DIR efektif harus ikut HAT_AA_HOME.
got=$(HAT_AA_HOME=/tmp/aa-home-probe HAT_QUEST_DIR= python3 scripts/hat-validate.py --quest-dir 2>/dev/null)
[ "$got" = "/tmp/aa-home-probe/quests" ] || note "hat-validate QUEST_DIR abaikan HAT_AA_HOME (dapat: ${got:-kosong})"
# hat-exec tidak boleh memaksa jalur wallet wrapper yang tidak dibundle kit.
grep -q 'setdefault("AA_WALLET_MODE"' scripts/hat-exec.py && note "hat-exec memaksa AA_WALLET_MODE (data/aa-home/.env diabaikan)"
for s in scripts/hat-exec-gated.sh scripts/aa-autopilot.sh; do
  grep -q '\.env\.local' "$s" || note "$s tidak memuat .env.local (env instalasi kosong di cron)"
done

# 4. Uji perilaku helper: HAT_AA_HOME harus benar-benar dipakai, bukan cuma disebut.
# Bug A1 dulu lolos karena tidak ada yang menguji nilai hasil resolve-nya.
if [ -d node_modules/typescript ]; then
  tmp=$(mktemp -d)
  npx --no-install tsc src/lib/aaHome.ts --outDir "$tmp" --module commonjs \
      --target es2019 --skipLibCheck --esModuleInterop >/dev/null 2>&1
  got=$(HAT_AA_HOME=/tmp/aa-home-probe node -e "console.log(require('$tmp/aaHome').AA_HOME)" 2>/dev/null)
  [ "$got" = "/tmp/aa-home-probe" ] || note "AA_HOME abaikan HAT_AA_HOME (dapat: ${got:-kosong})"
  got=$(env -u HAT_AA_HOME node -e "console.log(require('$tmp/aaHome').AA_HOME)" 2>/dev/null)
  case "$got" in */.airdrop-agent) : ;; *) note "default AA_HOME bukan ~/.airdrop-agent (dapat: ${got:-kosong})" ;; esac
  got=$(HAT_AA_BIN=/opt/aa-probe node -e "console.log(require('$tmp/aaHome').AA_BIN)" 2>/dev/null)
  [ "$got" = "/opt/aa-probe" ] || note "AA_BIN abaikan HAT_AA_BIN (dapat: ${got:-kosong})"
  rm -rf "$tmp"
else
  echo "  · tsc tidak ada — uji perilaku dilewati (butuh npm ci)"
fi

if [ "$fail" -eq 0 ]; then echo "aa-home OK"; exit 0; fi
echo "aa-home GAGAL"; exit 1
