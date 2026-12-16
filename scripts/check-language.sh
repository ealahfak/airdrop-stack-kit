#!/bin/bash
# Wrapper for check-language.py — keeps the CI step and local habit identical.
set -euo pipefail
cd "$(dirname "$0")/.."
exec python3 scripts/check-language.py
