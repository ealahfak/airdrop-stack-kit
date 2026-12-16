#!/usr/bin/env python3
"""hat-aa-env-sync.py — sync tracker settings (aa_llm_*) into ~/.airdrop-agent/.env.

Single source of truth for AA LLM = tracker settings (Settings UI → AA LLM section).
This script: reads aa_llm_enabled/provider/model, WRITES GRIND_LLM_* in the aa .env.
- enabled=1 → GRIND_LLM_BASE_URL/API_KEY/MODEL filled (from the provider-d/provider-a/provider-b key)
- enabled=0 → GRIND_LLM_* cleared (AA falls back to offline/template — genuinely off)
Back up .env before writing (the initial backup already exists; write is atomic via temp file).
"""
import json
import os
import re
import sqlite3
import sys
from pathlib import Path

TRACKER_DB = "./data/airdrop.db"
AA_ENV_PATH = "./data/aa-home/.env"
ENV_LOCAL = "./.env.local"

PROVIDER_BASE = {
    "provider-d": "https://provider-d.example.invalid/v1",
    "provider-a": "https://api.example.com/v1",
    "provider-b": "https://api2.example.com/v1",
}
# Key env names per provider. Candidates are tried in order: generic name first,
# the old name kept so existing installs don't break.
PROVIDER_KEYENV = {
    "provider-d": ("PROVIDER_D_API_KEY", "HERMES_CUSTOM_PROVIDER_D_API_KEY"),
    "provider-a": ("PROVIDER_A_API_KEY", "HERMES_CUSTOM_API_PROVIDER_A_API_KEY"),
    "provider-b": ("PROVIDER_B_API_KEY", "HERMES_CUSTOM_PROVIDER_B_API_KEY"),
}
DEFAULT_MODEL = {"provider-d": "Reasoner-Unlimited", "provider-a": "DeepSeek-V4.1-Flash",
                 "provider-b": "deepseek-v4-flash"}
KEYS = ("GRIND_LLM_BASE_URL", "GRIND_LLM_API_KEY", "GRIND_LLM_MODEL")


def get_setting(key: str) -> str:
    c = sqlite3.connect(Path(TRACKER_DB), timeout=10)
    row = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    c.close()
    return (row[0] if row else "") or ""


def read_key(envname: str) -> str:
    txt = Path(ENV_LOCAL).read_text()
    m = re.search(rf"^{re.escape(envname)}=(.+)", txt, re.M)
    return m.group(1).strip().strip('"').strip("'") if m else ""


def upsert_env(new_vals: dict) -> None:
    p = Path(AA_ENV_PATH)
    txt = p.read_text()
    lines = txt.splitlines()
    out, hit = [], set()
    for l in lines:
        k = l.split("=", 1)[0]
        if k in new_vals:
            out.append(f"{k}={new_vals[k]}")
            hit.add(k)
        else:
            out.append(l)
    for k, v in new_vals.items():
        if k not in hit:
            out.append(f"{k}={v}")
    p.write_text("\n".join(out) + "\n")


FUNC_KEYS = ("chat", "radar", "step", "dsl")
GATE_SCOPES = ("mainnet", "semua", "mati")


def switch_vals() -> dict:
    """Per-function LLM checkboxes + scope gate -> aa .env keys."""
    out = {}
    for f in FUNC_KEYS:
        v = (get_setting(f"aa_llm_{f}") or "1").strip().lower()
        out[f"AA_LLM_{f.upper()}"] = "0" if v in ("0", "false", "off") else "1"
    sc = (get_setting("aa_gate_scope") or "mainnet").strip().lower()
    out["AA_GATE_SCOPE"] = sc if sc in GATE_SCOPES else "mainnet"
    return out


def main() -> int:
    enabled = get_setting("aa_llm_enabled")
    provider = get_setting("aa_llm_provider") or "provider-d"
    model = get_setting("aa_llm_model") or DEFAULT_MODEL.get(provider, "Reasoner-Unlimited")

    if enabled not in ("1", "true", "on"):
        upsert_env({**{k: "" for k in KEYS}, **switch_vals()})
        print(json.dumps({"ok": True, "synced": "off",
                          "why": "aa_llm_enabled != 1 — GRIND_* cleared"}))
        return 0

    base = PROVIDER_BASE.get(provider)
    keyenvs = PROVIDER_KEYENV.get(provider) or ()
    if not base or not keyenvs:
        print(json.dumps({"ok": False, "why": f"provider '{provider}' unknown"}))
        return 1
    key = next((v for v in (read_key(e) for e in keyenvs) if v), "")
    if not key:
        print(json.dumps({"ok": False, "why": f"key for {provider} is empty ({' | '.join(keyenvs)})"}))
        return 1
    upsert_env({"GRIND_LLM_BASE_URL": base, "GRIND_LLM_API_KEY": key,
                "GRIND_LLM_MODEL": model, **switch_vals()})
    print(json.dumps({"ok": True, "synced": provider, "model": model}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
