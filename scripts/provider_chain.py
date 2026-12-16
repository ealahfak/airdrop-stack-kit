"""provider_chain.py — endpoint+key source per provider, used by every hat-* LLM script.

Provider is chosen from the tracker setting `llm_provider` (Settings → LLM UI).
Chain: chosen provider first → fallback provider-a → provider-b (proven live order).
Keys come from ./.env.local (HERMES_CUSTOM_*). No key is ever printed.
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
    # provider-c: base not yet verified live — goes last in the chain if a key exists
    "provider-c": {
        "base": "https://provider-c.example.invalid/v1/chat/completions",
        "key_env": "HERMES_CUSTOM_PROVIDER_C_API_KEY",
    },
}

FALLBACK_ORDER = ["provider-a", "provider-d", "provider-b", "provider-c"]

# Fallback models per provider: used when the primary model answers 404/400 (model name
# pulled/renamed upstream) or comes back empty. Model names are NOT portable across
# providers — so this list is per provider, not one global list.
MODEL_FALLBACK = {
    # names taken from /v1/models live on 28 Nov; bare "DeepSeek-V4-Flash" does NOT exist (404)
    "provider-a": ["DeepSeek-V4.1-Flash", "DeepSeek-V4-Flash-0731-UNCENSORED"],
    # provider-b 1 Dec: deepseek-v4.1-flash 503 constantly (model retired) → deepseek-v4-flash
    # measured 1.4-8.2s returning complete JSON 4/4 runs. Model names are NOT portable to provider-a.
    "provider-b": ["deepseek-v4-flash", "nemotron-3.5-lightning"],
}


def build_chain(preferred: str) -> list:
    """Return [(base, key), ...]: preferred first, then the other fallbacks that have a key."""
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
    """Try the provider chain one by one. Return (text, provider_used) or (None, None).

    errors (optional empty list passed in by the caller): filled with (provider, reason)
    per failure — 429/401/timeout/empty — so the UI can say WHY, not just RUSAK.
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
        # One fallback model per provider: 1 is enough; if both are dead it is the provider.
        models = [model] + [m for m in MODEL_FALLBACK.get(name, []) if m != model][:1]
        for m in models:
            # Upstream (provider-a) sometimes answers in 1.2s, 20s, even >45s — that is their
            # queue, not our bug. One retry keeps the verdict honest: 1x timeout != provider dead.
            # Only the transient class (timeout/empty/429/5xx) is retried.
            for attempt in (1, 2):
                try:
                    req = urllib.request.Request(base, data=_json.dumps({
                        "model": m, "max_tokens": max_tokens, "temperature": 0,
                        "messages": messages,
                    }).encode(), headers={"Content-Type": "application/json",
                                          "Authorization": f"Bearer {key}",
                                          "User-Agent": "Mozilla/5.0",
                                          "Accept": "*/*",
                                          # The edge provider hangs keep-alive HTTP/1.1 without this:
                                          # the same request answers in 1.4s with Connection: close, 25-60s+ without.
                                          "Connection": "close"})
                    raw = urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", "replace")
                    # provider-d appends the SSE marker `data: [DONE]` after the body — trim it.
                    if "data: [DONE]" in raw:
                        raw = raw.split("data: [DONE]")[0]
                    r = _json.loads(raw)
                    txt = (r["choices"][0]["message"].get("content") or "")
                    if usage_cb:
                        usage_cb()
                    if txt.strip():
                        return txt, name
                    reason = "empty"
                except Exception as e:  # provider dead/rejected — record the reason, go to fallback
                    reason = _why(e)
                # 404/400 = model name unknown on this provider → don't retry, swap model.
                model_mati = reason in ("HTTP 404", "HTTP 400")
                transien = not model_mati and (reason in ("timeout", "empty", "HTTP 429") or reason.startswith("HTTP 5"))
                if errors is not None:
                    errors.append((name, f"{reason} [{m}] (coba {attempt})" if transien else f"{reason} [{m}]"))
                if model_mati or not transien or attempt == 2:
                    break
                _t.sleep(2)
    return None, None
