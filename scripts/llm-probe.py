#!/usr/bin/env python3
"""llm-test endpoint helper — probe the active provider+model and run 1 mini function.

Used by the TEST button in Settings → LLM UI. Returns the probe result as JSON:
- provider/model under test (from settings)
- latency + the probe answer "reply OK"
- verdict SIAP/RUSAK
"""
import json
import re
import sqlite3
import sys
import time
import urllib.request

sys.path.insert(0, "./scripts")
from provider_chain import call_llm_chain, build_chain  # noqa: E402

DB = "./data/airdrop.db"


def probe() -> dict:
    db = sqlite3.connect(f"file:{DB}?mode=ro", uri=True, timeout=10)
    row_p = db.execute("SELECT value FROM settings WHERE key='llm_provider'").fetchone()
    row_m = db.execute("SELECT value FROM settings WHERE key='llm_model'").fetchone()
    provider = (row_p[0] if row_p else "provider-a")
    model = (row_m[0] if row_m else "deepseek-v4.1-flash")
    breaker = db.execute("SELECT value FROM settings WHERE key='llm_breaker_fails'").fetchone()
    db.close()

    chain = [(n, b[:28]) for n, b, _ in build_chain(provider)]
    errors: list = []
    t0 = time.time()
    txt, used = call_llm_chain(provider, model,
                               [{"role": "user", "content": "Balas tepat satu kata: OK"}],
                               max_tokens=64, timeout=30, errors=errors)  # one word only; 45s/a retry makes the UI wait 90s+
    latency = round(time.time() - t0, 1)
    ok = bool(txt and "OK" in txt[:20])
    # all-429 = the model is rate-limited (not broken) → suggest swapping model, not just "RUSAK"
    throttled = bool(errors) and not ok and all(r == "HTTP 429" for _, r in errors)
    return {
        "provider": provider,
        "model": model,
        "used_provider": used,
        "fallback_dipakai": used != provider if used else None,
        "latency_s": latency,
        "jawaban": (txt or "")[:30],
        "chain": chain,
        "breaker": int(breaker[0] if breaker else 0),
        "errors": errors,
        "verdict": "SIAP" if ok else ("THROTTLE 429 — ganti model/provider" if throttled else "RUSAK/TIMEOUT"),
    }


if __name__ == "__main__":
    print(json.dumps(probe()))
