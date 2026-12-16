#!/usr/bin/env bash
# Gate for the agent home location. Run on every executor tick (hat-exec-gated.sh) + manually.
# Fail = some route/script still hardcodes ~/.airdrop-agent, so an install
# placed in data/aa-home (setup.sh) shows an identity from another host's home (A1).
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
fail=0
note() { printf '  ✗ %s\n' "$*"; fail=1; }

# 1. The only place allowed to write ~/.airdrop-agent = src/lib/aaHome.ts (default fallback).
bad=$(grep -rn '\.airdrop-agent' src --include='*.ts' --include='*.tsx' \
      | grep -v '^src/lib/aaHome.ts:' | grep -vE '^\S+:[0-9]+:\s*(//|\*)' || true)
[ -n "$bad" ] && { note "hardcoded .airdrop-agent in src (use @/lib/aaHome):"; printf '%s\n' "$bad"; }

# 2. The helper must read the installer env.
grep -q 'HAT_AA_HOME' src/lib/aaHome.ts || note "aaHome.ts does not read HAT_AA_HOME"

# 3. Cron scripts must honor HAT_AA_HOME (otherwise a clean install uses the host home).
grep -q 'HAT_AA_HOME' scripts/aa-sync-runs.py || note "aa-sync-runs.py ignores HAT_AA_HOME"
# Test behavior, not grep: the effective QUEST_DIR must follow HAT_AA_HOME.
got=$(HAT_AA_HOME=/tmp/aa-home-probe HAT_QUEST_DIR= python3 scripts/hat-validate.py --quest-dir 2>/dev/null)
[ "$got" = "/tmp/aa-home-probe/quests" ] || note "hat-validate QUEST_DIR ignores HAT_AA_HOME (got: ${got:-empty})"
# hat-exec must not force a wallet-wrapper path the kit does not bundle.
grep -q 'setdefault("AA_WALLET_MODE"' scripts/hat-exec.py && note "hat-exec forces AA_WALLET_MODE (data/aa-home/.env ignored)"
for s in scripts/hat-exec-gated.sh scripts/aa-autopilot.sh; do
  grep -q '\.env\.local' "$s" || note "$s does not load .env.local (install env empty in cron)"
done

# 4. Test helper behavior: HAT_AA_HOME must actually be used, not just mentioned.
# Bug A1 slipped through before because nobody tested the resolved value.
if [ -d node_modules/typescript ]; then
  tmp=$(mktemp -d)
  npx --no-install tsc src/lib/aaHome.ts --outDir "$tmp" --module commonjs \
      --target es2019 --skipLibCheck --esModuleInterop >/dev/null 2>&1
  got=$(HAT_AA_HOME=/tmp/aa-home-probe node -e "console.log(require('$tmp/aaHome').AA_HOME)" 2>/dev/null)
  [ "$got" = "/tmp/aa-home-probe" ] || note "AA_HOME ignores HAT_AA_HOME (got: ${got:-empty})"
  got=$(env -u HAT_AA_HOME node -e "console.log(require('$tmp/aaHome').AA_HOME)" 2>/dev/null)
  case "$got" in */.airdrop-agent) : ;; *) note "default AA_HOME is not ~/.airdrop-agent (got: ${got:-empty})" ;; esac
  got=$(HAT_AA_BIN=/opt/aa-probe node -e "console.log(require('$tmp/aaHome').AA_BIN)" 2>/dev/null)
  [ "$got" = "/opt/aa-probe" ] || note "AA_BIN ignores HAT_AA_BIN (got: ${got:-empty})"
  rm -rf "$tmp"
else
  echo "  · tsc not present — behavior test skipped (needs npm ci)"
fi

if [ "$fail" -eq 0 ]; then echo "aa-home OK"; exit 0; fi
echo "aa-home FAILED"; exit 1
