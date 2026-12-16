"""provider_chain.py — sumber endpoint+key per provider, dipakai semua hat-* LLM script.

Provider dipilih dari settings tracker `llm_provider` (UI Setelan → LLM).
Chain: provider terpilih dulu → fallback provider-a → provider-b (urutan hidup terbukti).
Key dari ./.env.local (HERMES_CUSTOM_*). Nol key dicetak.
"""

PROVIDERS = {
    "provider-a": {
        "base": "https://api.example.com/v1/chat/completions",
        "key_env": "HERMES_CUSTOM_API_PROVIDER_A_API_KEY",
    },
    "provider-d": {
        "base": "https://provider-d.example.invalid/v1/chat/completions",
        "key_env": "HERMES_CUSTOM_PROVIDER_D_API_KEY",
    },
    "provider-b": {
        "base": "https://api2.example.com/v1/chat/completions",
        "key_env": "HERMES_CUSTOM_PROVIDER_B_API_KEY",
    },
    # provider-c: base belum diverifikasi live — masuk chain terakhir kalau key ada
    "provider-c": {
        "base": "https://provider-c.example.invalid/v1/chat/completions",
        "key_env": "HERMES_CUSTOM_PROVIDER_C_API_KEY",
    },
}

FALLBACK_ORDER = ["provider-a", "provider-d", "provider-b", "provider-c"]

# Model cadangan per provider: dipakai kalau model utama balas 404/400 (nama model
# dicabut/diganti di hulu) atau kosong. Nama model TIDAK portable antar provider —
# jadi daftar ini per provider, bukan satu daftar global.
MODEL_FALLBACK = {
    # nama diambil dari /v1/models live 28 Nov; "DeepSeek-V4-Flash" polos TIDAK ada (404)
    "provider-a": ["DeepSeek-V4.1-Flash", "DeepSeek-V4-Flash-0731-UNCENSORED"],
    # provider-b 1 Des: deepseek-v4.1-flash 503 konstan (model pensiun) → deepseek-v4-flash
    # terukur 1.4-8.2s balas JSON utuh 4/4 run. Nama model TIDAK portable ke provider-a.
    "provider-b": ["deepseek-v4-flash", "nemotron-3.5-lightning"],
}


def build_chain(preferred: str) -> list:
    """Kembalikan [(base, key), ...]: preferred dulu, lalu fallback lain yang key-nya ada."""
    import re
    envtxt = open("./.env.local").read()
    keys = re.findall(r"^([A-Z_]*(?:API_KEY|TOKEN)[A-Z_]*)=(.{8,})", envtxt, re.M)
    keymap = dict(keys)

    chain = []
    order = ([preferred] if preferred in PROVIDERS else []) + [p for p in FALLBACK_ORDER if p != preferred]
    for name in order:
        cfg = PROVIDERS[name]
        key = keymap.get(cfg["key_env"])
        if key:
            chain.append((name, cfg["base"], key))
    return chain


def call_llm_chain(preferred_provider: str, model: str, messages: list, max_tokens: int,
                   timeout: int = 240, usage_cb=None, errors: list | None = None):
    """Coba chain provider satu-satu. Return (text, provider_used) atau (None, None).

    errors (opsional, list kosong yang dioper caller): diisi (provider, alasan) per
    kegagalan — 429/401/timeout/empty — supaya UI bisa bilang KENAPA, bukan cuma RUSAK.
    """
    import json as _json
    import urllib.error
    import urllib.request

    def _why(e):
        if isinstance(e, urllib.error.HTTPError):
            return f"HTTP {e.code}"
        if isinstance(e, TimeoutError):
            return "timeout"
        return type(e).__name__

    import time as _t
    chain = build_chain(preferred_provider)
    for name, base, key in chain:
        # Model cadangan satu provider: cukup 1, kalau dua-duanya mati berarti providernya.
        models = [model] + [m for m in MODEL_FALLBACK.get(name, []) if m != model][:1]
        for m in models:
            # Upstream (provider-a) kadang balas 1.2s, 20s, bahkan >45s — antrean di sisi mereka,
            # bukan bug kita. Satu percobaan ulang bikin verdict jujur: timeout 1x != provider mati.
            # Hanya kelas transien (timeout/empty/429/5xx) yang diulang.
            for attempt in (1, 2):
                try:
                    req = urllib.request.Request(base, data=_json.dumps({
                        "model": m, "max_tokens": max_tokens, "temperature": 0,
                        "messages": messages,
                    }).encode(), headers={"Content-Type": "application/json",
                                          "Authorization": f"Bearer {key}",
                                          "User-Agent": "Mozilla/5.0",
                                          "Accept": "*/*",
                                          # Edge provider menggantung keep-alive HTTP/1.1 tanpa ini:
                                          # request sama balas 1.4s dengan Connection: close, 25-60s+ tanpa.
                                          "Connection": "close"})
                    raw = urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", "replace")
                    # provider-d menempelkan marker SSE `data: [DONE]` di belakang body — potong.
                    if "data: [DONE]" in raw:
                        raw = raw.split("data: [DONE]")[0]
                    r = _json.loads(raw)
                    txt = (r["choices"][0]["message"].get("content") or "")
                    if usage_cb:
                        usage_cb()
                    if txt.strip():
                        return txt, name
                    reason = "empty"
                except Exception as e:  # provider mati/ditolak — catat alasan, lanjut fallback
                    reason = _why(e)
                # 404/400 = nama model tak dikenal di provider ini → jangan diulang, ganti model.
                model_mati = reason in ("HTTP 404", "HTTP 400")
                transien = not model_mati and (reason in ("timeout", "empty", "HTTP 429") or reason.startswith("HTTP 5"))
                if errors is not None:
                    errors.append((name, f"{reason} [{m}] (coba {attempt})" if transien else f"{reason} [{m}]"))
                if model_mati or not transien or attempt == 2:
                    break
                _t.sleep(2)
    return None, None
