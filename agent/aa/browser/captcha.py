"""Captcha handling: detect, then solve with 2captcha / anti-captcha, else hand off.

No bypass tricks — a real solving service. Without a key the runner returns
`manual` and the quest pauses for the operator (screenshot included).
"""
from __future__ import annotations

import asyncio
import re
import time

import requests

from .. import config, db
from ..log import get_logger

log = get_logger("captcha")

PROVIDERS = ("2captcha", "sctg", "anticaptcha", "boterdrop", "cfsolve")  # boterdrop :8000 · cfsolve :8001
SITEKEYS = {
    "recaptcha": r'(?:data-sitekey="([^"]+)"|g-recaptcha"[^>]*data-sitekey="([^"]+)")',
    "hcaptcha": r'data-sitekey="([^"]+)"[^>]*class="[^"]*h-captcha',
    "turnstile": r'cf-turnstile[^>]*data-sitekey="([^"]+)"',
}


def sitekey_of(html: str, kind: str) -> str:
    rx = SITEKEYS.get(kind) or r'data-sitekey="([^"]+)"'
    m = re.search(rx, html, re.I | re.S)
    if m:
        return next((g for g in m.groups() if g), "")
    m = re.search(r'data-sitekey="([^"]+)"', html, re.I)
    if m:
        return m.group(1)
    m = re.search(r'sitekey["\']?\s*[:=]\s*["\'](0x[0-9A-Za-z_-]{10,})', html)
    if m:
        return m.group(1)
    # Privy/React renders the widget without data-sitekey; the sitekey sits in the iframe
    # path challenges.cloudflare.com/.../<0xSITEKEY>/...
    m = re.search(r'challenges\.cloudflare\.com/[^"\'\s]*?(0x[0-9A-Za-z_-]{10,})', html)
    return m.group(1) if m else ""


def attr_of(html: str, name: str) -> str:
    m = re.search(rf'{name}="([^"]*)"', html, re.I)
    return m.group(1) if m else ""


def detect(page_html: str, url: str) -> dict | None:
    if "cf-challenge" in page_html or "Just a moment" in page_html:
        return {"type": "cloudflare", "sitekey": ""}
    for kind, rx in SITEKEYS.items():
        m = re.search(rx, page_html, re.I)
        if m:
            return {"type": kind, "sitekey": next(g for g in m.groups() if g)}
    # Order matters: hCaptcha embeds the string "g-recaptcha-response" (compat) in the
    # HTML, so check hcaptcha FIRST — otherwise an hCaptcha widget is reported as
    # recaptcha and the solver calls the wrong method (lightfaucet 10 Dec).
    if "h-captcha" in page_html or "hcaptcha.com" in page_html:
        return {"type": "hcaptcha", "sitekey": ""}
    if "g-recaptcha" in page_html:
        return {"type": "recaptcha", "sitekey": ""}
    if "cf-turnstile" in page_html:
        return {"type": "turnstile", "sitekey": ""}
    return None


async def solve_in_session(page, timeout: int = None) -> dict:
    """Solve Turnstile IN THIS BROWSER (not a transplanted token).

    Two paths:
      1. auto-pass — the managed widget solves itself; we poll the value of
         `[name=cf-turnstile-response]` until it is filled (headful/stealth browser).
      2. click the widget — click the checkbox area inside the challenges.cloudflare.com
         frame, then poll again.
    Returns {"state": "solved"|"pending", "via": "auto"|"click"|None}.
    """
    timeout = timeout or int(__import__("os").environ.get("AA_TURNSTILE_WAIT", "40"))
    js = ("() => { const e = document.querySelector('[name=cf-turnstile-response]');"
          " return e ? (e.value || '') : ''; }")

    async def _token() -> str:
        try:
            return str(await page.evaluate(js) or "")
        except Exception:  # noqa: BLE001
            return ""

    for _ in range(0, timeout, 2):
        tok = await _token()
        if tok:
            return {"state": "solved", "via": "auto", "len": len(tok)}
        await asyncio.sleep(2)

    # Click the widget in the Turnstile frame (fallback). A cross-origin frame can
    # still be reached through a Playwright frame locator.
    try:
        for fr in page.frames:
            if "challenges.cloudflare.com" not in (fr.url or ""):
                continue
            for sel in ("input[type=checkbox]", "label", "body"):
                try:
                    loc = fr.locator(sel).first
                    await loc.click(timeout=2500, force=True)
                    break
                except Exception:  # noqa: BLE001
                    continue
            break
    except Exception:  # noqa: BLE001
        pass

    for _ in range(0, timeout, 2):
        tok = await _token()
        if tok:
            return {"state": "solved", "via": "click", "len": len(tok)}
        await asyncio.sleep(2)
    return {"state": "pending", "via": None}


async def solve_on_page(page) -> dict:
    html = await page.content()
    found = detect(html, page.url)
    if not found:
        return {"present": False}
    # The sitekey sometimes only exists in the Turnstile frame URL (the widget is built
    # by JS, the iframe has no src attribute in the HTML — LoopLabs/Privy 8 Dec).
    if not found.get("sitekey"):
        for fr in getattr(page, "frames", []) or []:
            m = re.search(r"(0x[0-9A-Za-z_-]{10,})", fr.url or "")
            if m:
                found["sitekey"] = m.group(1)
                break
    if not found.get("sitekey"):
        # hCaptcha/react-hcaptcha sends the sitekey via JS (captcha_hook.js),
        # not an HTML attribute — lightfaucet.ai 10 Dec. Also check the frame param.
        for fr in getattr(page, "frames", []) or []:
            m = re.search(r"[?&#]sitekey=([0-9a-zA-Z-]{20,})", fr.url or "")
            if m:
                found["sitekey"] = m.group(1)
                break
    if not found.get("sitekey"):
        try:
            sk = await page.evaluate("() => window.__AA_HCAP_SITEKEY || ''")
            if sk:
                found["sitekey"] = sk
        except Exception:  # noqa: BLE001
            pass
    log.info("captcha detected: %s on %s", found["type"], page.url)
    db.event("captcha", f"{found['type']} on {page.url}")
    if found["type"] == "cloudflare" and not found["sitekey"]:
        for _ in range(4):
            await asyncio.sleep(4)
            if "Just a moment" not in await page.title():
                return {"present": True, "type": "cloudflare", "state": "auto-cleared"}
        return {"present": True, "type": "cloudflare", "state": "manual"}
    if not found["sitekey"]:
        return {"present": True, "type": found["type"], "state": "manual", "reason": "sitekey not found"}
    # Turnstile: try to solve it IN THIS SESSION first (native token, not refused by the site).
    if found["type"] == "turnstile":
        ins = await solve_in_session(page)
        if ins.get("state") == "solved":
            return {"present": True, "type": "turnstile", "state": "solved",
                    "via": f"in-session:{ins.get('via')}"}
    prov = config.env("CAPTCHA_PROVIDER", "").lower()
    key = config.env("CAPTCHA_API_KEY")
    if prov not in PROVIDERS or (prov in ("2captcha", "anticaptcha") and not key):
        return {"present": True, "type": found["type"], "state": "manual",
                "reason": "set CAPTCHA_PROVIDER + CAPTCHA_API_KEY"}
    # SCTG does NOT register hCaptcha as a function (88-function index, checked 11 Dec):
    # create "succeeds" but the result is random — 1 success out of 4 attempts. Do not
    # burn 3x150 s per run: hand it to the operator (default), or force it
    # with CAPTCHA_ALLOW_HCAPTCHA=1 if you want to gamble on the random chance.
    if prov == "sctg" and found["type"] == "hcaptcha" and not config.env_bool("CAPTCHA_ALLOW_HCAPTCHA", False):
        return {"present": True, "type": "hcaptcha", "state": "manual",
                "reason": "provider sctg does not support hCaptcha (Turnstile/reCAPTCHA OK)"}
    solve_timeout = 180
    try:
        token = await asyncio.to_thread(_solve, prov, key, found["type"], found["sitekey"],
                                        page.url, timeout=solve_timeout)
    except Exception as e:  # noqa: BLE001
        log.warning("captcha solve failed: %s", e)
        return {"present": True, "type": found["type"], "state": "manual", "reason": str(e)}
    await _inject(page, found["type"], token)
    return {"present": True, "type": found["type"], "state": "solved"}


def _solve(provider: str, key: str, kind: str, sitekey: str, url: str, timeout: int = 180,
           action: str = "", cdata: str = "") -> str:
    if provider == "boterdrop":
        base = config.env("CAPTCHA_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
        # boterdrop-solver 11 Des: /hcaptcha (proxy SCTG, key di config.json-nya),
        # /turnstile tetap Camoufox lokal. Urutan endpoint = jenis captcha.
        ep = "hcaptcha" if kind == "hcaptcha" else "turnstile"
        r = requests.get(f"{base}/{ep}", timeout=30,
                         params={"url": url, "sitekey": sitekey})
        r.raise_for_status()
        tid = (r.json() or {}).get("task_id")
        if not tid:
            raise RuntimeError(f"boterdrop: no task_id ({r.text[:120]})")
        end = time.time() + timeout
        while time.time() < end:
            time.sleep(2)
            q = requests.get(f"{base}/result", timeout=30, params={"id": tid}).json()
            st = str(q.get("status") or "").lower()
            if st in ("success", "done"):
                val = q.get("value") or q.get("token") or ""
                if val:
                    return val
                raise RuntimeError("boterdrop: empty token")
            if st == "error":
                raise RuntimeError(f"boterdrop: {q.get('value') or q.get('message')}")
        raise TimeoutError("boterdrop timeout")
    if provider == "cfsolve":
        # Request-based solver without a browser (turnstile-cfsolve :8001).
        # Turnstile only; hCaptcha/reCAPTCHA still go through boterdrop/SCTG.
        if kind != "turnstile":
            raise RuntimeError(f"cfsolve does not support {kind} (Turnstile only)")
        base = config.env("CFSOLVE_URL", "http://127.0.0.1:8001/solve")
        payload = {"url": url, "sitekey": sitekey, "timeout": min(int(timeout), 240)}
        if action:
            payload["action"] = action
        r = requests.post(base, json=payload, timeout=min(int(timeout), 240) + 30)
        d = r.json() or {}
        if d.get("ok") and d.get("token"):
            return d["token"]
        raise RuntimeError(f"cfsolve: {d.get('error') or str(d)[:160]}")
    if provider in ("2captcha", "sctg"):
        # SCTG (sctg.xyz) uses the 2captcha API (in.php/res.php), with a different base URL.
        base = "https://sctg.xyz" if provider == "sctg" else config.env("CAPTCHA_BASE_2CAP", "https://2captcha.com").rstrip("/")
        method = {"recaptcha": "userrecaptcha", "hcaptcha": "hcaptcha", "turnstile": "turnstile"}[kind]
        form = {"key": key, "method": method, "googlekey" if kind == "recaptcha" else "sitekey": sitekey,
                "pageurl": url, "json": 1}
        if action:
            form["action"] = action
        if cdata:
            form["data"] = cdata
        tries = 1 if provider == "2captcha" else 3  # SCTG hCaptcha sesekali UNSOLVABLE
        last = ""
        for _try in range(tries):
            r = requests.post(f"{base}/in.php", timeout=30, data=form).json()
            if r.get("status") != 1:
                last = str(r.get("request"))
                if "UNSOLVABLE" in last:
                    time.sleep(2)
                    continue
                raise RuntimeError(f"{provider}: {last}")
            cid = r["request"]
            end = time.time() + timeout
            while time.time() < end:
                time.sleep(5)
                q = requests.get(f"{base}/res.php", timeout=30,
                                 params={"key": key, "action": "get", "id": cid, "json": 1}).json()
                if q.get("status") == 1:
                    return q["request"]
                if q.get("request") != "CAPCHA_NOT_READY":
                    last = str(q.get("request"))
                    break
            if "UNSOLVABLE" in last:
                continue  # try a new task
        raise RuntimeError(f"{provider}: {last or 'timeout'} (after {tries} attempts)")
    # anticaptcha
    task = {"type": {"recaptcha": "RecaptchaV2TaskProxyless", "hcaptcha": "HCaptchaTaskProxyless",
                     "turnstile": "TurnstileTaskProxyless"}[kind],
            "websiteURL": url, "websiteKey": sitekey}
    if action:
        task["action"] = action
    if cdata:
        task["data"] = cdata
    r = requests.post("https://api.anti-captcha.com/createTask", timeout=30,
                      json={"clientKey": key, "task": task}).json()
    if r.get("errorId"):
        raise RuntimeError(f"anticaptcha: {r.get('errorDescription')}")
    tid = r["taskId"]
    end = time.time() + timeout
    while time.time() < end:
        time.sleep(5)
        q = requests.post("https://api.anti-captcha.com/getTaskResult", timeout=30,
                          json={"clientKey": key, "taskId": tid}).json()
        if q.get("status") == "ready":
            sol = q["solution"]
            return sol.get("gRecaptchaResponse") or sol.get("token") or ""
        if q.get("errorId"):
            raise RuntimeError(f"anticaptcha: {q.get('errorDescription')}")
    raise TimeoutError("anticaptcha timeout")


async def _inject(page, kind: str, token: str) -> None:
    js = {
        "recaptcha": """(t) => { document.querySelectorAll('[name=g-recaptcha-response],#g-recaptcha-response')
            .forEach(e => { e.style.display='block'; e.value=t; e.innerHTML=t; });
            if (window.___grecaptcha_cfg) for (const k in ___grecaptcha_cfg.clients||{}) {
              const c = ___grecaptcha_cfg.clients[k]; const cb = c && (c.callback||(c.c1&&c.c1.callback));
              if (cb) try { cb(t); } catch(_){} } }""",
        "hcaptcha": """(t) => { document.querySelectorAll('[name=h-captcha-response],[name=g-recaptcha-response]')
            .forEach(e => { e.value=t; e.innerHTML=t; });
            if (window.hcaptcha && hcaptcha.getResponse) {} }""",
        "turnstile": """(t) => { document.querySelectorAll('[name=cf-turnstile-response]')
            .forEach(e => { e.value=t; });
            document.querySelectorAll('input[type=hidden]').forEach(e => {
              if (e.name && e.name.includes('turnstile')) e.value = t; }); }""",
    }.get(kind)
    if js:
        try:
            await page.evaluate(js, token)
        except Exception as e:  # noqa: BLE001
            log.warning("captcha inject failed: %s", e)


def solve_token(provider: str, key: str, kind: str, sitekey: str, url: str, *,
                action: str = "", cdata: str = "", timeout: int = 180) -> str:
    """Public provider call used by the Cloudflare layer (turnstile kind)."""
    return _solve(provider, key, "turnstile" if kind in ("turnstile", "managed") else kind,
                  sitekey, url, timeout, action, cdata)


async def inject_token(page, token: str) -> int:
    """Write a token into every turnstile field in every frame and fire callbacks."""
    js = """(t) => {
      let n = 0;
      document.querySelectorAll('input[name*=turnstile],textarea[name*=turnstile]').forEach(e => {
        e.value = t; e.dispatchEvent(new Event('input', {bubbles:true}));
        e.dispatchEvent(new Event('change', {bubbles:true})); n++;
      });
      const cb = window.__aaTsCallback || window.turnstileCallback;
      if (typeof cb === 'function') { try { cb(t); } catch (_) {} }
      const ts = window.turnstile;
      if (ts && ts.getResponse) {
        document.querySelectorAll('.cf-turnstile,[data-turnstile]').forEach(el => {
          const id = el.getAttribute('data-callback');
          if (id && typeof window[id] === 'function') { try { window[id](t); } catch (_) {} }
        });
      }
      return n;
    }"""
    total = 0
    for frame in page.frames:
        try:
            total += await frame.evaluate(js, token) or 0
        except Exception:  # noqa: BLE001
            continue
    return total
