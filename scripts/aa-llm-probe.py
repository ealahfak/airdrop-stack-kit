#!/usr/bin/env python3
"""aa-llm-probe.py — LIVE probe of the airdrop-agent LLM path (GRIND_*).

Called by the POST /api/settings/aa-llm-test route. Reads the tracker settings
aa_llm_provider/aa_llm_model/aa_llm_enabled, writes GRIND_* temporarily into the
process env, then calls humanize.llm (the real AA harness). JSON output: verdict
SIAP/RUSAK + provider/model/duration/reply.
"""
import json
import os
import re
import sqlite3
import time
from pathlib import Path

TRACKER_DB = "./data/airdrop.db"
AA_ENV = "./data/aa-home/.env"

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


def get_setting(key: str) -> str:
    c = sqlite3.connect(Path(TRACKER_DB), timeout=10)
    row = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    c.close()
    return (row[0] if row else "") or ""


def read_key(envname: str) -> str:
    txt = Path("./.env.local").read_text()
    m = re.search(rf"^{re.escape(envname)}=(.+)", txt, re.M)
    return m.group(1).strip().strip('"').strip("'") if m else ""


FUNCS = ("chat", "radar", "step", "dsl")


class _FakePage:
    """DOM stub for the step-path test: fixed button candidates, no browser."""

    async def evaluate(self, _js, _arg=None):
        return ["Claim", "Verify", "Connect Wallet"]


class _FakeBrowser:
    page = _FakePage()


def _run_func(name: str, humanize) -> dict:
    """Call the REAL path of each function. SIAP only when the answer parses on that path."""
    import asyncio
    import time as _t

    if not humanize.func_on(name):
        return {"func": name, "state": "OFF", "why": f"AA_LLM_{name.upper()}=0"}
    t = _t.time()
    try:
        if name == "chat":
            out = humanize.llm("Balas: OK", system="Jawab 1-2 kata.", max_tokens=1024, temperature=0.3)
            ok, why = bool(out), (out or "kosong")[:60]
        elif name == "radar":
            from aa.radar import score as _s
            d, why = _s._llm_delta({"text": "Testnet points program, join quest for airdrop allocation.",
                                    "kind": "telegram"})
            ok = str(why).startswith("LLM:")
        elif name == "step":
            from aa.quest import runner as _r

            async def _no_click(_b, _t, timeout=0, attempts=0):  # don't click anything
                return None

            _r._click_topmost = _no_click  # probe: exercise the LLM path only, DOM untouched
            got = asyncio.run(_r._llm_click_fix(_FakeBrowser(), "Verify"))
            ok, why = bool(got), f"picked={got}"
        else:
            from aa.quest import dsl as _d
            steps, warn = _d.steps_from_probe({"title": "Test", "url": "https://example.com",
                                               "fields": ["email"],
                                               "text": "Klik tombol Claim untuk klaim poin testnet."})
            ok, why = bool(steps), f"steps={len(steps)} {warn[:1]}"
        return {"func": name, "state": "SIAP" if ok else "GAGAL",
                "ms": int((_t.time() - t) * 1000), "detail": str(why)[:120]}
    except Exception as e:  # noqa: BLE001
        return {"func": name, "state": "GAGAL", "ms": int((_t.time() - t) * 1000),
                "detail": f"{type(e).__name__}: {str(e)[:100]}"}


def main() -> int:
    t0 = time.time()
    enabled = get_setting("aa_llm_enabled")
    provider = get_setting("aa_llm_provider") or "provider-d"
    model = get_setting("aa_llm_model") or DEFAULT_MODEL.get(provider, "Reasoner-Unlimited")
    if enabled not in ("1", "true", "on"):
        print(json.dumps({"verdict": "OFF", "prov": None, "why": "aa_llm_enabled != 1"}))
        return 0
    base = PROVIDER_BASE.get(provider)
    keyenvs = PROVIDER_KEYENV.get(provider) or ()
    if not base or not keyenvs:
        print(json.dumps({"verdict": "RUSAK", "why": f"provider '{provider}' unknown"}))
        return 0
    key = next((v for v in (read_key(e) for e in keyenvs) if v), "")
    if not key:
        print(json.dumps({"verdict": "RUSAK", "why": f"key for {provider} is empty ({' | '.join(keyenvs)})"}))
        return 0
    os.environ["GRIND_LLM_BASE_URL"] = base
    os.environ["GRIND_LLM_API_KEY"] = key
    os.environ["GRIND_LLM_MODEL"] = model
    os.environ["LLM_MOCK"] = "0"
    try:
        import sys
        sys.path.insert(0, "./vendor/airdrop-agent")
        from aa import humanize
        if "--all" in sys.argv:
            rows, fails = [], 0
            for f in FUNCS:
                r = _run_func(f, humanize)
                rows.append(r)
                if r["state"] == "GAGAL":
                    fails += 1
                    if fails >= 2:
                        break
            print(json.dumps({"verdict": "SIAP" if any(r["state"] == "SIAP" for r in rows) else "RUSAK",
                              "prov": provider, "model": model, "all": True,
                              "rows": rows, "dt": round(time.time() - t0, 1)}))
            return 0
        out = humanize.llm("Balas: OK", system="Jawab 1-2 kata.", max_tokens=1024, temperature=0.3)
        dt = round(time.time() - t0, 1)
        if out:
            print(json.dumps({"verdict": "SIAP", "prov": provider, "model": model,
                              "dt": dt, "reply": out[:120]}))
        else:
            print(json.dumps({"verdict": "RUSAK", "prov": provider, "model": model,
                              "dt": dt, "why": "llm() did not answer (empty/timeout)"}))
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"verdict": "RUSAK", "prov": provider, "model": model,
                          "why": f"{type(e).__name__}: {str(e)[:160]}"}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
