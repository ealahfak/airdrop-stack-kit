"""Quest runner: turns declarative steps into browser + chain actions.

Every step is recorded as proof. A failed step retries once, screenshots, then either
continues (soft) or aborts the quest (hard). Nothing here bypasses `safe_send`/guards.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import pathlib
import random
import requests

from .. import config, db, gates, guard, policy
from .. import budget
from ..browser import flows
from ..browser.engine import Browser
from ..jsonio import Denied, Gate
from ..log import get_logger
from ..social import telegram, x
from ..testnet import faucets
from ..wallet import send as sender
from . import adapters, progress, verify


def upload_path(val: dict) -> pathlib.Path:
    """The upload path must live under proofs/ or data/ — stops exfiltrating a wallet keystore outside the workspace."""
    p = pathlib.Path(str(val.get("path") or "")).expanduser()
    p = (p if p.is_absolute() else config.HOME / p).resolve()
    roots = [config.PROOF_DIR.resolve(), config.DATA_DIR.resolve()]
    if not any(p.is_relative_to(r) for r in roots) or not p.is_file():
        raise Denied(f"upload path refused: {p}")
    return p

log = get_logger("quest")

# Retry pacing. Two attempts at a fixed 2s gap re-runs the same race; the second
# attempt is only worth making once the page has had time to finish rendering.
DEFAULT_ATTEMPTS = 3
DEFAULT_BACKOFF = 2.0

# --- overlay / consent primitives ------------------------------------------------
# Sites stack three different blockers: cookie banner, Terms of use, and a login
# modal. `dismiss` only knows the first. These helpers click what is visible and
# report what they did so a template never has to guess with raw `eval`.

_TERMS_JS = r"""() => {
  const vis = e => !!(e && e.offsetWidth && e.offsetHeight);
  const norm = e => ((e.innerText || e.textContent || '') + ' ' + (e.getAttribute?.('aria-label') || '')).toLowerCase();
  // Only a checkbox whose context is really terms. The first checkbox on a page is
  // usually "remember me"/"newsletter" — ticking it is the wrong action.
  const termRe = /terms|syarat|privacy|kebijakan|policy|agree|accept|read and/i;
  const box = e => (e.closest('form,[role=dialog],section,article') || e);
  let cb = [...document.querySelectorAll('input[type=checkbox]')]
    .find(e => vis(e) && termRe.test(norm(box(e))));
  if (!cb) {
    const lab = [...document.querySelectorAll('[role=checkbox],label')]
      .find(e => vis(e) && termRe.test(norm(e)));
    if (lab) cb = lab.querySelector('input') || lab;
  }
  if (!cb) return { ok: true, checked: false, absent: true };
  if (cb.checked === false) cb.click();
  const checked = !!(cb.checked === true || cb.getAttribute('aria-checked') === 'true');
  if (!checked) return { ok: false, checked, accepted: false, reason: 'checkbox-not-checked' };
  const scope = cb.closest('[role=dialog],form,section,article') || document;
  const okBtn = t => /^(accept|i accept|agree|i agree|setuju|terima|i agree to the terms)$/i.test(t);
  const btns = [...scope.querySelectorAll('button,[role=button]')].filter(vis);
  const btn = btns.find(x => okBtn((x.innerText || '').trim()))
           || [...document.querySelectorAll('button,[role=button]')]
                .filter(vis).find(x => okBtn((x.innerText || '').trim()));
  if (!btn) return { ok: false, checked, accepted: false, reason: 'no-accept-button' };
  btn.click();
  // A clicked button does not mean the modal closed (a dialog can refuse the submit).
  // The checkbox still visible = the modal is still open. Dialog text cannot be used:
  // its own checkbox label reads "I accept the terms" and always matches.
  const still = vis(cb);
  return { ok: !still, checked, accepted: true, modal_open: still };
}"""

_OVERLAY_JS = r"""() => {
  const vis = e => !!(e && e.offsetWidth && e.offsetHeight);
  let n = 0;
  for (const sel of ['[aria-label="Close"]','[aria-label="close"]','[aria-label*="Dismiss"]','button[title="Close"]'])
    for (const el of document.querySelectorAll(sel))
      if (vis(el)) { el.click(); n++; }
  for (const b of document.querySelectorAll('button,[role=button]')) {
    const t = (b.innerText || '').trim();
    // "skip"/"not now"/"ok" are deliberately ABSENT: those buttons often close a login modal
    // or pick a dangerous default. Only close labels are safe.
    if (vis(b) && /^(close|dismiss|tutup|got it|mengerti)$/i.test(t)) { b.click(); n++; }
  }
  return { closed: n };
}"""

_TOPMOST_JS = r"""(label) => {
  const vis = e => !!(e && e.offsetWidth && e.offsetHeight);
  const want = String(label || '').trim().toLowerCase();
  const all = [...document.querySelectorAll('button,[role=button],a,li,div[tabindex]')]
    .filter(e => vis(e) && ((e.innerText || '').trim().toLowerCase().includes(want)));
  if (!all.length) return 'none';
  // Exact first: "sign in" must not fall through to "sign in with google" just because
  // of DOM order, and then have Playwright click the wrong element.
  const exact = all.filter(e => (e.innerText || '').trim().toLowerCase() === want);
  const pref = all.filter(e => (e.innerText || '').trim().toLowerCase().startsWith(want));
  const el = exact[0] || pref[0];
  if (!el) return 'none';
  const mode = exact.length ? 'exact' : 'prefix';
  el.scrollIntoView({block: 'center', inline: 'center'});
  const r = el.getBoundingClientRect();
  const top = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
  return (top && (el === top || el.contains(top) || top.contains(el))) ? 'ok:' + mode : 'blocked';
}"""


async def _accept_terms(b, attempts: int = 3) -> dict:
    out = {"ok": False, "checked": False, "accepted": False}
    for i in range(attempts):
        out = await b.page.evaluate(_TERMS_JS) or out
        out["attempts"] = i + 1
        if out.get("ok"):
            return out
        await asyncio.sleep(0.6)
    return out


async def _dismiss_overlays(b) -> dict:
    out = await b.page.evaluate(_OVERLAY_JS) or {"closed": 0}
    return {"closed": int(out.get("closed") or 0)}


async def _click_topmost(b, text: str, timeout: int | None = None, attempts: int = 3) -> dict:
    """Click `text`, but only after the element is actually on top (not under a modal)."""
    state = "none"
    for i in range(attempts):
        state = await b.page.evaluate(_TOPMOST_JS, text)
        if str(state).startswith("ok"):
            await b.click(text=text, exact=state == "ok:exact", timeout=timeout)
            return {"clicked": text, "attempts": i + 1}
        # `blocked` = a modal/overlay is covering it; give the overlay time to close, then retry.
        await asyncio.sleep(0.8)
    raise Denied(f"cannot click '{text}': {state}")


async def _llm_click_fix(b, want: str) -> str | None:
    """The LLM picks the right button label when `click` fails.

    Safe and bounded:
      - only for `click` steps (never wallet/sign/tx/deploy);
      - candidates MUST be buttons/links visible in the DOM (the LLM cannot invent one);
      - opt-in per quest: `allow_llm_retry: true`;
      - LLM unavailable / parse failure = return None (the old path applies).
    """
    from .. import humanize

    if not humanize.llm_available() or not humanize.func_on("step"):
        return None
    try:
        cands = await b.page.evaluate("""() => [...document.querySelectorAll('button,a,[role=button]')]
            .filter((e) => e.offsetWidth > 0 && e.offsetHeight > 0)
            .map((e) => (e.innerText || e.getAttribute('aria-label') || '').trim())
            .filter(Boolean).slice(0, 40)""")
    except Exception:  # noqa: BLE001
        return None
    if not cands:
        return None
    prompt = (f"Button we want to click: {want!r}. Candidates on the page: {cands}.\n"
              'Pick the ONE most likely candidate. Reply with JSON only: {"text": "<candidate>"} '
              'or {"text": null}.')
    out = humanize.llm(prompt, system="You pick the correct button label from the list. JSON only.",
                       max_tokens=80, temperature=0)
    if not out:
        return None
    import json as _json
    import re as _re
    m = _re.search(r"\{.*\}", out, _re.S)
    try:
        pick = (_json.loads(m.group(0)) if m else {}).get("text")
    except ValueError:
        return None
    if not isinstance(pick, str) or not pick.strip():
        return None
    pick = pick.strip()
    norm = {c.lower(): c for c in cands}
    exact = norm.get(pick.lower())
    if not exact:
        subs = [c for c in cands if pick.lower() in c.lower() or c.lower() in pick.lower()]
        if not subs:
            return None
        exact = subs[0]
    try:
        await _click_topmost(b, exact, timeout=8000, attempts=2)
    except Denied:
        return None
    return exact


async def _find_address_input(b) -> str | None:
    """Re-read the DOM: find the wallet address input when the template selector is stale.

    Only visible text inputs that look like an address (id/name/placeholder/aria).
    Never touches password/hidden/checkbox. The candidate is tagged with a temporary
    attribute so it can serve as a stable selector for `b.fill`.
    """
    try:
        return await b.page.evaluate("""() => {
            const re = /(address|wallet|0x|recipient|public\\s*key)/i;
            const vis = (e) => e.offsetWidth > 0 || e.offsetHeight > 0;
            const inputs = [...document.querySelectorAll('input')]
              .filter(e => vis(e) && !/password|hidden|checkbox|radio|submit|button/i.test(e.type || ''));
            const probe = (e) => [e.id, e.name, e.placeholder, e.getAttribute('aria-label') || ''].join(' ');
            const pick = inputs.find(e => re.test(probe(e)))
                      || inputs.find(e => (e.type || 'text') === 'text');
            if (!pick) return null;
            pick.setAttribute('data-aa-target', '1');
            return '[data-aa-target="1"]';
        }""")
    except Exception:  # noqa: BLE001
        return None


def _chain_auto(q: dict, map_path=None) -> tuple[str, dict]:
    """`chain: auto` — pick the chain matching the site's project.

    Source of truth: ~/.airdrop-agent/chain_map.json (origin -> chain). The map is filled when
    a builder/operator assigns a chain to that site. With no entry, do not guess:
    use the sepolia default and report `unresolved` so it shows up in the proof.
    """
    import json as _json
    from urllib.parse import urlsplit
    host = (urlsplit(q.get("url") or "").hostname or "").lower()
    path = map_path or (config.HOME / "chain_map.json")
    try:
        mapping = _json.loads(pathlib.Path(path).read_text())
    except Exception:  # noqa: BLE001
        mapping = {}
    chain = str((mapping.get(host) or "")).strip()
    if chain:
        try:
            policy.chain(chain)
            return chain, {"chain_auto": chain, "host": host}
        except SystemExit:
            pass
    return "sepolia", {"chain_auto": None, "host": host, "note": "unresolved"}


def _rpc_url(chain: str) -> str:
    c = policy.chain(chain)
    return c.get("rpc") or (os.environ.get(c.get("rpc_env") or "", "") if c.get("rpc_env") else "")


def _receipt(chain: str, tx: str, timeout: int = 20) -> dict:
    """Read the receipt ourselves; `confirmed: true` from the wallet bridge is not status proof.

    Without this, a reverted tx (status 0x0) still counts as done for `verify: tx`.
    """
    url = _rpc_url(chain)
    if not url:
        return {"ok": False, "why": "rpc unknown"}
    try:
        r = requests.post(url, json={"jsonrpc": "2.0", "id": 1, "method": "eth_getTransactionReceipt",
                                     "params": [tx]}, timeout=timeout)
        res = (r.json() or {}).get("result")
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "why": f"rpc error: {type(e).__name__}"}
    if not res:
        return {"ok": False, "why": "receipt not there yet"}
    return {"ok": str(res.get("status")) == "0x1", "status": res.get("status"),
            "address": res.get("contractAddress")}


_WALLET_PICK_ORDER = ("use a wallet", "continue with wallet", "connect wallet")
_WALLET_ENTRIES = ("MetaMask", "Browser wallet", "Injected", "Rabby", "Coinbase Wallet")


async def _pick_wallet(b) -> dict:
    """Click the site's own wallet path: 'Use a wallet' -> an EIP-6963 entry.

    Without this every template has to invent two DOM clicks, and a site renaming a label
    kills the template. Tolerant: a missing entry is skipped, connect is still attempted.
    """
    opened = None
    for label in _WALLET_PICK_ORDER:
        try:
            await _click_topmost(b, label, timeout=4000, attempts=1)
            opened = label
            break
        except Denied:
            continue
    entry = None
    for name in _WALLET_ENTRIES:
        try:
            await _click_topmost(b, name, timeout=5000, attempts=1)
            entry = name
            break
        except Denied:
            continue
    return {"opened": opened, "entry": entry}




def retry_delays(attempts: int, backoff: float) -> list[float]:
    """Gaps between attempts: backoff, 2x, 4x... — never a fixed interval.

    A fixed 2s retry re-runs the same race. The gap has to grow so the page has
    time to finish rendering before the next attempt.
    """
    return [backoff * (2 ** i) for i in range(max(0, attempts - 1))]
# A click that finds nothing is a hard failure: the button being absent means the
# quest cannot proceed, and soft-failing it used to turn "no button" into a green run.
HARD = {"assert_text", "goto", "tx", "deploy", "sign", "click", "wallet"}


def _render(val, identity_id: str, q: dict):
    """Substitute {{url}}, {{email}}, {{wallet}} … in step values."""
    from ..browser import flows

    if not isinstance(val, (str, dict, list)):
        return val
    values = flows.identity_values(identity_id)
    values["url"] = q.get("url", "")
    if isinstance(val, str):
        for k, v in values.items():
            if v or k != "url":
                val = val.replace("{{" + k + "}}", str(v or ""))
        return val
    if isinstance(val, list):
        return [_render(v, identity_id, q) for v in val]
    return {k: _render(v, identity_id, q) for k, v in val.items()}


def _login_needs(q: dict) -> list[str]:
    out: list[str] = []
    for raw in q.get("steps") or []:
        step, val = next(iter(raw.items()))
        target = val.get("target", "") if isinstance(val, dict) else str(val or "")
        if step in ("follow", "like", "retweet", "post", "repost", "join"):
            if "x.com" in target or "twitter.com" in target or step in ("like", "retweet"):
                if "x" not in out:
                    out.append("x")
            elif "t.me" in target:
                if "telegram" not in out:
                    out.append("telegram")
            elif target.startswith("@"):
                if "x" not in out:
                    out.append("x")
        if step in ("discord", "discord_post"):
            if "discord" not in out:
                out.append("discord")
    return out


async def _do_social(step: str, val: str, identity_id: str) -> dict:
    kind = step
    if kind == "follow":
        if val.startswith("@"):
            out = await x.follow(identity_id, [val], limit=1)
            return out[0] if out else {"status": "failed"}
        return await telegram.join(identity_id, telegram.parse_target(val))
    if kind == "like":
        return await x.like(identity_id, val)
    if kind == "retweet":
        return await x.repost(identity_id, val)
    if kind == "post":
        return await x.post(identity_id, val)
    if kind == "join":
        return await telegram.join(identity_id, telegram.parse_target(val))
    if kind == "react":
        return await telegram.react(identity_id, val)
    return {"skipped": kind}


# Literals the `api` step must never reach. This step uses `requests`
# FROM THE AGENT PROCESS, so it is not bound by CORS the way `page.evaluate` is:
# `api: {url: http://169.254.169.254/latest/meta-data/}` really did
# return cloud credentials into the proof DB.
_PRIVATE_HOSTS = {"localhost", "localhost.localdomain", "ip6-localhost", "metadata.google.internal"}


def api_url_ok(url: str) -> str:
    """Reject an `api` step aimed at loopback/link-local/private networks. Returns the url unchanged."""
    import ipaddress
    from urllib.parse import urlparse

    raw = str(url or "").strip()
    if not raw:
        raise Denied("api without a url")
    u = urlparse(raw)
    if u.scheme not in ("http", "https"):
        raise Denied(f"api scheme {u.scheme or '?'} not allowed")
    host = (u.hostname or "").strip().rstrip(".").lower()
    if not host:
        raise Denied("api without a host")
    if host in _PRIVATE_HOSTS or host.endswith(".local") or host.endswith(".internal"):
        raise Denied(f"api to an internal host: {host}")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        # inet_aton shorthand: "127.1", "10.1", "0x7f.1" still resolve
        # to loopback on Linux → they must be normalised, not treated as hostnames.
        ip = _ipv4_shorthand(host)
        if ip is None:
            return raw
    if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
        raise Denied(f"api to a private IP: {host}")
    return raw


def _ipv4_shorthand(host: str):
    """`127.1` / `10.1` / `0x7f.1` → IPv4Address; not an IPv4 form → None."""
    import ipaddress

    parts = host.split(".")
    if not 1 <= len(parts) <= 4:
        return None
    nums = []
    for part in parts:
        try:
            nums.append(int(part, 0) if part.lower().startswith("0x") else int(part, 10))
        except ValueError:
            return None
    if any(n < 0 or n > 255 for n in nums):
        return None
    if len(nums) < 4:  # inet_aton: bagian terakhir mengisi sisa oktet
        nums += [0] * (4 - len(nums))
    try:
        return ipaddress.IPv4Address(".".join(str(n) for n in nums))
    except ValueError:
        return None


async def _do_step(b: Browser, step: str, val, identity_id: str, q: dict, proof: list[dict],
                   timeout=None) -> dict:
    ad = adapters.get(q.get("platform", "generic"))
    if step == "goto":
        r = await b.goto(val)
        await flows.dismiss(b)
        cap = await b.solve_captcha_if_present()
        if cap.get("present"):
            proof.append({"captcha": cap})
        return r
    if step == "dismiss":
        n = await flows.dismiss(b)
        return {"dismissed": n}
    if step == "accept_terms":
        out = await _accept_terms(b)
        if not out.get("ok"):
            raise Denied(f"terms not accepted yet (checked={out.get('checked')})")
        return out
    if step == "dismiss_overlays":
        return await _dismiss_overlays(b)
    if step == "click_topmost":
        try:
            return await _click_topmost(b, str(val), timeout=timeout)
        except Denied:
            # Re-read the DOM: the button label changed (lightfaucet 11 Dec) → the LLM picks
            # from candidates that are actually visible. Opt-in per template.
            fixed = await _llm_click_fix(b, str(val)) if q.get("allow_llm_retry") else None
            if not fixed:
                raise
            cap = await b.solve_captcha_if_present()
            await b.click(text=fixed, exact=False, timeout=timeout)
            return {"clicked": fixed, "llm_recovery": True, "wanted": str(val), "captcha": cap}
    if step == "click":
        try:
            await b.click(text=val, exact=False, timeout=timeout)
        except Exception as e:  # noqa: BLE001
            msg = str(e)
            # An overlay/portal covers the button (LoopLabs 8 Dec: "subtree intercepts
            # pointer events"). One failed click used to kill the quest. Now: dismiss the
            # overlay then click the topmost element. Other errors are still raised.
            if "intercepts pointer events" not in msg and "Timeout" not in type(e).__name__:
                raise
            await _dismiss_overlays(b)
            try:
                await _click_topmost(b, val, timeout=timeout, attempts=3)
            except Denied:
                # LLM recovery (opt-in): label wrong/changed → the LLM picks from the
                # DOM candidates. Click only; never wallet/sign/tx.
                fixed = await _llm_click_fix(b, val) if q.get("allow_llm_retry") else None
                if not fixed:
                    raise
                cap = await b.solve_captcha_if_present()
                return {"clicked": fixed, "captcha": cap, "llm_recovery": True, "wanted": val}
            cap = await b.solve_captcha_if_present()
            return {"clicked": val, "captcha": cap, "fallback": "topmost"}
        cap = await b.solve_captcha_if_present()
        if cap.get("state") == "solved":
            # The captcha only finishes after the first click (lightfaucet 10 Dec:
            # the first submit only surfaced the hCaptcha). Click once more so the
            # submit actually carries the token — with no extra step in the template.
            await asyncio.sleep(1.2)
            try:
                await b.click(text=val, exact=False, timeout=timeout)
            except Exception:  # noqa: BLE001 — let verify be the judge
                pass
            return {"clicked": val, "captcha": cap, "reclicked": True}
        return {"clicked": val, "captcha": cap}
    if step == "click_optional":
        # For buttons that appear ONLY once (cookie banner, onboarding modal,
        # a "got it" tooltip). Plain `click` waits 15s then fails the whole
        # quest if the element is gone — even though the quest is healthy, just
        # idempotent. `checkin` has worked this way from the start; this is its partner.
        try:
            await b.click(text=val, exact=False, timeout=timeout)
            cap = await b.solve_captcha_if_present()
            return {"clicked": val, "optional": True, "captcha": cap}
        except Exception as e:  # noqa: BLE001
            return {"clicked": val, "optional": True, "absent": True,
                    "why": type(e).__name__}
    if step == "wallet":
        wants = val.get("connect") if isinstance(val, dict) else val in ("connect", "connect_wallet")
        if not wants:
            return {"wallet": val}
        pick = {}
        if isinstance(val, dict) and str(val.get("pick", "")).lower() == "auto":
            pick = await _pick_wallet(b)
        # The provider reads the origin from the frame URL. If the page is still on
        # chrome-error://chromewebdata (navigation not settled, or a failed goto) the
        # origin comes back as "chromewebdata" and the connect gate asks for approval
        # against a host that does not exist. Wait for a real origin first.
        for _ in range(20):
            host = await b.page.evaluate("() => location.hostname || ''")
            if host and "chromewebdata" not in host:
                break
            await asyncio.sleep(0.5)
        else:
            raise Denied("page has no real origin yet (still on an error page)")
        out = await b.connect_wallet()
        need = [e for e in out.get("events", []) if "approval needed" in str(e.get("result", ""))]
        if need:
            raise Gate(f"wallet connect needs approval: {need[-1].get('method')} @ {need[-1].get('origin')}")
        # A wallet step that connects nothing must not pass. Every step after it
        # (click, verify) then runs against a disconnected page and the run either
        # fails late or — worse — verifies a page that was never personalised.
        #
        # `connected` alone is not enough: the bridge can report that the provider
        # answered (events non-empty) while never filling in the account list, so
        # always resolve the accounts themselves before calling this a success.
        prov = out.get("provider") or {}
        accts = prov.get("accounts") or []
        if not accts:
            prov = await b._request_accounts()
            accts = prov.get("accounts") or []
            out["provider"] = prov
        if not accts:
            err = prov.get("error") or "no accounts returned"
            raise Denied(f"wallet not connected: {err}")
        out["accounts"] = accts
        if pick:
            out["pick"] = pick
        # Accounts mean the wallet answered, not that the site logged us in. Most
        # quests only need the address (faucet, waitlist, read-only), so requiring a
        # session by default would fail sites that legitimately never create one —
        # ammora and stabilizer both connect cleanly and set no cookie. Templates for
        # dApps that gate everything behind a login (Privy/Dynamic SIWE) opt in with
        # `wallet: {connect: true, auth: true}`.
        sess = out.get("session") or {}
        out["auth_session"] = bool(sess.get("session"))
        wants_auth = bool(val.get("auth", False)) if isinstance(val, dict) else False
        if wants_auth and not sess.get("session"):
            raise Denied(
                "wallet connected but no login session formed "
                f"({sess.get('note') or 'no auth cookie/token'}); "
                "the dApp needs a signature — check the picker order and that the "
                "click is trusted"
            )
        return out
    if step == "switch":
        return {"chain": val, "note": "chain pinned at session start"}
    if step == "fill":
        sel = val.get("selector") or ""
        try:
            await b.fill(val.get("value", ""), selector=sel)
            return {"filled": sel}
        except Exception:  # noqa: BLE001
            # Stale selector → re-read the DOM and find the address input ourselves.
            # Only for an explicit selector that failed; other errors (empty value) still propagate.
            alt = await _find_address_input(b) if q.get("allow_llm_retry") else None
            if not alt:
                raise
            await b.fill(val.get("value", ""), selector=alt)
            return {"filled": alt, "wanted": sel, "remapped": True}
    if step == "form":
        r = await flows.fill_form(b, identity_id, overrides=val.get("values"),
                                  otp_sender=val.get("otp_sender", ""), otp_subject=val.get("otp_subject", ""))
        if r["missing"]:
            proof.append({"missing_fields": r["missing"]})
        return r
    if step == "type":
        await b.type_into(val.get("selector", "input"), val.get("value", ""))
        return {"typed": val.get("selector")}
    if step == "press":
        await b.press(val)
        return {"pressed": val}
    if step == "select":
        await b.select(val.get("selector", "select"), val.get("value", ""))
        return {"selected": val.get("selector")}
    if step == "scroll":
        await b.scroll(val)
        return {"scrolled": val}
    if step == "wait":
        await asyncio.sleep(float(val))
        return {"waited": val}
    if step == "sleep_rand":
        lo, hi = float(val[0]), float(val[1])
        d = random.uniform(lo, hi)
        await asyncio.sleep(d)
        return {"slept": round(d, 1)}
    if step == "assert_text":
        ok = await b.wait_for(val, timeout=int(timeout or 45000))
        if not ok:
            shot = await b.screenshot(f"fail_{config.slug(val)}")
            raise Denied(f"expected text not found: {val} (screenshot {shot})")
        return {"asserted": val}
    if step == "screenshot":
        p = await b.screenshot(val)
        proof.append({"screenshot": p})
        return {"screenshot": p}
    if step == "eval":
        return {"eval": str(await b.page.evaluate(val))[:300]}
    if step == "back":
        await b.back()
        return {"back": True}
    if step == "upload":
        p = upload_path(val)
        await b.upload(val.get("selector", "input[type=file]"), str(p))
        return {"uploaded": str(p)}
    if step == "manual":
        shot = await b.screenshot("manual")
        proof.append({"manual": val, "screenshot": shot})
        return {"manual": val}
    if step == "faucet":
        return await faucets.claim(b, identity_id, val.get("chain") or q.get("chain"), val.get("name", ""))
    if step == "tx":
        out = await asyncio.to_thread(sender.send, val.get("chain") or q.get("chain"), identity_id,
                                      val.get("label", ""), val["to"], value_wei=int(float(val.get("value", 0)) * 10 ** policy.decimals(val.get("chain") or q.get("chain") or "sepolia")),
                                      calldata=val.get("data", "0x"), broadcast=True, task=q["id"], via="quest")
        proof.append({"tx": out.get("tx")})
        return out
    if step == "deploy":
        from ..testnet import deploy

        return await asyncio.to_thread(deploy.run, val.get("chain") or q.get("chain"), identity_id,
                                       val.get("kind", "erc20"), val.get("args", {}))
    if step == "sign":
        from ..wallet import sign as signer

        return await asyncio.to_thread(signer.personal, identity_id, val.get("label", ""), val.get("message", ""),
                                       val.get("origin", b.page.url))
    if step == "api":
        import requests

        api_url_ok(val.get("url"))  # Denied when it points at an internal host/private literal
        method = val.get("method", "GET").upper()
        r = requests.request(method, val["url"], headers=val.get("headers"), json=val.get("json"), timeout=30)
        return {"status": r.status_code, "body": r.text[:300]}
    if step == "if_text":
        found = await b.wait_for(val.get("text", ""), timeout=val.get("timeout", 5000))
        if found:
            return {"branch": "found", "next": getattr(ad, "hint", None)}
        return {"branch": "not-found"}
    if step == "checkin":
        try:
            await b.click(text=val, exact=False)
            db.record_checkin(q["id"], True, {"step": val})
            return {"checkin": val}
        except Exception:  # noqa: BLE001
            db.record_checkin(q["id"], False, {"step": val})
            return {"checkin": val, "already": True}
    if step in ("follow", "like", "retweet", "post", "join", "react"):
        return await _do_social(step, val, identity_id)
    # Custom step loader — the "custom skill" plug of aa. Falls here when it is not a DSL primitive.
    from . import step_loader
    custom = await step_loader.dispatch(step, val, b, identity_id, q, proof)
    if custom is not None:
        return custom
    raise Denied(f"unhandled step {step}")


async def run(q: dict, identity_id: str, *, dry: bool = False, headless: bool = True) -> dict:
    guard.check_kill()
    errs = __import__("aa.quest.dsl", fromlist=["validate"]).validate(q)
    if errs:
        raise Denied("invalid quest: " + "; ".join(errs))
    chain = q.get("chain") or ""
    chain_note = {}
    if chain:
        if chain.strip().lower() == "auto":
            chain, chain_note = _chain_auto(q)
            # The tx/deploy/faucet steps read q["chain"], not the local variable — without
            # writing it back they receive the literal "auto" and fail.
            q["chain"] = chain
        else:
            policy.chain(chain)

    proof: list[dict] = []
    if dry:
        return {"quest": q["id"], "steps": [next(iter(s)) for s in q["steps"]], "dry": True}

    # Login pre-flight: a quest that needs X/Telegram/Discord parks before burning steps.
    needs = _login_needs(q)
    if needs and not dry:
        from .. import session

        for platform in needs:
            res = await session.ensure(identity_id, platform)
            if res["state"] != "ok":
                db.execute("INSERT INTO runs(quest_id,identity_id,status,started_at,proof) VALUES(?,?,?,?,?)",
                           (q["id"], identity_id, "parked", db.now(), json.dumps([{"login": platform, **res}])))
                db.event("quest", f"parked {q['id']}: {platform} {res['state']}", identity_id, level="warn")
                return {"quest": q["id"], "ok": True, "parked": True, "needs_login": platform,
                        "login_state": res["state"], "proof": [{"login": platform, **res}],
                        "next": [f"aa social login {platform} --identity {identity_id}"]}
    run_id = db.execute("INSERT INTO runs(quest_id,identity_id,status,started_at) VALUES(?,?,?,?)",
                        (q["id"], identity_id, "running", db.now()))
    pr = progress.Progress(progress.key(run_id, q["id"]))
    pr.begin(quest=q["id"], identity=identity_id, total=len(q["steps"]))
    db.event("quest", f"start {q['id']}", identity_id)
    # Per-card budget: no `budget:` block → activate() turns the state off (legacy behaviour).
    # One process can run many quests (run_daily), so reset it on every run.
    budget.activate(q)

    try:
        if q.get("gate") or (policy.mode() == "safe" and q.get("platform") in adapters.GATED):
            payload = {"_kind": "quest", "quest_id": q["id"], "identity": identity_id}
            gates.require("quest", f"Run quest {q.get('name') or q['id']} on {q.get('platform')} "
                                   f"({len(q['steps'])} steps, chain {chain or '-'})", payload)
        # The adapter is chosen at quest level, not step level: the Browser is built before
        # the first step is read, so `wallet: {adapter: retium}` must be known here.
        want_retium = any(
            isinstance(v, dict) and str(v.get("adapter", "")).lower() == "retium"
            for raw in q.get("steps") or []
            for k, v in raw.items() if k == "wallet"
        )
        async with Browser(identity_id, profile=f"quest-{config.slug(q['id'])[:18]}", chain=chain or "sepolia",
                           headless=headless, retium_adapter=want_retium) as b:
            ad = adapters.get(q.get("platform", "generic"))
            await ad.prepare(b, q)
            # Baseline before any step runs. A completion word that is already here
            # is page furniture; only what appears afterwards is our doing.
            baseline = await verify.snapshot(b, q)
            for idx, raw in enumerate(q["steps"]):
                step, val = next(iter(raw.items()))
                val = _render(val, identity_id, q)
                # Pacing is per-quest: a dApp that renders client-side needs longer
                # than a static check-in page. A step that fails twice is retried
                # with growing gaps instead of the same 2s every time — the second
                # attempt after 8s succeeds where 2s only repeated the same race.
                attempts = max(1, int(q.get("step_attempts") or DEFAULT_ATTEMPTS))
                backoff = float(q.get("backoff") or DEFAULT_BACKOFF)
                delays = retry_delays(attempts, backoff)
                step_timeout = q.get("step_timeout")
                last_err = None
                pr.step_start(idx, step, val)
                for attempt in range(1, attempts + 1):
                    try:
                        out = await _do_step(b, step, val, identity_id, q, proof,
                                             timeout=step_timeout)
                        pr.step_done(idx, step, val, out)
                        proof.append({"i": idx, "step": step, "ok": True, "out": out})
                        if attempt > 1:
                            proof.append({"i": idx, "recovered_on_attempt": attempt})
                        last_err = None
                        break
                    except Gate:
                        raise
                    except Exception as e:  # noqa: BLE001
                        last_err = e
                        pr.step_fail(idx, step, val, f"{type(e).__name__}: {str(e)[:200]}", attempt)
                        proof.append({"i": idx, "step": step, "ok": False, "attempt": attempt,
                                      "error": f"{type(e).__name__}: {str(e)[:200]}"})
                        shot = await b.screenshot(f"err_{idx}_{attempt}")
                        proof.append({"screenshot": shot})
                        if attempt < attempts:
                            delay = delays[attempt - 1]
                            log.info("step %s attempt %s/%s failed (%s), retry in %.1fs",
                                     step, attempt, attempts, type(e).__name__, delay)
                            await asyncio.sleep(delay)
                if last_err is not None:
                    if step in HARD:
                        pr.end("failed", reason=f"{step}: {last_err}")
                        raise last_err
                    pr.step_softfail(idx, step, val, str(last_err))
                    log.warning("soft-fail step %s after %s attempts: %s", step, attempts, last_err)
            await ad.after(b, q, proof)
            # Honest outcome: a run that survived its steps is not automatically a win.
            # A quest that parks on a manual step has no verdict yet — the human step
            # is what decides it, and the page will be re-read on the next run.
            parked = any(p.get("step") == "manual" for p in proof)
            verdict = ({"state": verify.UNVERIFIED, "reason": "manual step pending",
                        "done_markers": [], "blocked_markers": []} if parked
                       else await verify.check(b, q, ad, before=baseline))
            proof.append({"verify": verdict})
            if parked:
                # A manual step is not a near-success — it is work the machine cannot
                # do. Record it as blocked with the reason, so the operator sees an
                # unfinished quest instead of a run that looks like it almost worked.
                manual_steps = [p.get("manual") for p in proof if p.get("manual")]
                reason = f"needs manual step: {manual_steps[0] if manual_steps else 'unspecified'}"
                db.execute("UPDATE runs SET status='blocked', proof=?, ended_at=? WHERE id=?",
                           (json.dumps(proof, default=str), db.now(), run_id))
                db.execute("UPDATE quests SET status='blocked', updated_at=? WHERE id=?",
                           (db.now(), q["id"]))
                pr.end("blocked", reason=reason, verdict="blocked")
                db.event("quest", f"blocked {q['id']} ({reason})", identity_id, level="warn")
                return {"quest": q["id"], "ok": False, "parked": True, "blocked": True,
                        "reason": reason, "proof": proof, "run": run_id,
                        "next": ["finish the manual step in the browser profile, then re-run",
                                 "aa quest run " + q["id"]]}

            # `verify: proof` — a quest whose work goes through an SDK/HTTP (zero on-page
            # signal). A custom step marks `verified` once its proof is
            # confirmed (ASCI: deploy+send mined, errored=false).
            if str(q.get("verify") or "").lower() == "proof":
                outs = [p.get("out") for p in proof
                        if isinstance(p.get("out"), dict) and "verified" in p["out"]]
                okp = bool(outs) and all(o.get("verified") for o in outs)
                ev = outs[-1] if outs else {}
                verdict = {"state": verify.VERIFIED if okp else verify.UNVERIFIED,
                           "reason": (ev.get("reason") or f"proof: {len(outs)} custom step(s)") if okp
                                     else (ev.get("reason") or "custom step did not report verified"),
                           "done_markers": [str(ev.get("deploy") or ""), str(ev.get("send") or "")] if okp else [],
                           "blocked_markers": [] if okp else ["proof-missing"],
                           "evidence": ev}
                if proof and isinstance(proof[-1], dict) and "verify" in proof[-1]:
                    proof[-1]["verify"] = verdict

            # `verify: tx` — this quest's proof is the on-chain receipt, not page text.
            # Without it a deploy quest always ended `unverified` even when the tx succeeded.
            if str(q.get("verify") or "").lower() == "tx":
                hits = [p.get("out") for p in proof
                        if isinstance(p.get("out"), dict) and (p["out"].get("tx") or p["out"].get("hash"))]
                if hits:
                    tx = hits[-1].get("tx") or hits[-1].get("hash")
                    rc = _receipt(q.get("chain") or chain, tx)
                    state_ok = rc.get("ok")
                    verdict = {"state": verify.VERIFIED if state_ok else verify.UNVERIFIED,
                               "reason": (f"tx receipt: {tx} (status {rc.get('status')})" if state_ok
                                          else f"tx {tx} did not succeed: {rc.get('why') or rc.get('status')}"),
                               "done_markers": [str(tx)] if state_ok else [],
                               "blocked_markers": [] if state_ok else ["tx-reverted"],
                               "evidence": {"tx": tx, **rc}}
                    # The evidence an audit reads is proof, not a local variable:
                    # write the tx verdict into the last verify entry so it does not look like
                    # "completion marker appeared" on a run that was really a tx.
                    if proof and isinstance(proof[-1], dict) and "verify" in proof[-1]:
                        proof[-1]["verify"] = verdict

            state = verdict["state"]
            if state == verify.VERIFIED:
                if q.get("daily"):
                    db.record_checkin(q["id"], True, {"proof": len(proof)})
                db.execute("UPDATE runs SET status='done', proof=?, ended_at=? WHERE id=?",
                           (json.dumps(proof, default=str), db.now(), run_id))
                db.execute("UPDATE quests SET status=?, updated_at=? WHERE id=?",
                           ("pending" if q.get("daily") else "done", db.now(), q["id"]))
                pr.end("done", reason=verdict.get("reason", ""), verdict="verified")
                db.event("quest", f"done {q['id']} (verified)", identity_id)
                db.bump_fail(q["id"], reset=True)
                return {"quest": q["id"], "ok": True, "verified": True, "proof": proof, "run": run_id}

            # unverified / failed: record what actually happened, do not claim a win.
            db.execute("UPDATE runs SET status=?, proof=?, ended_at=? WHERE id=?",
                       (state, json.dumps(proof, default=str), db.now(), run_id))
            fails = db.bump_fail(q["id"])
            limit = int(q.get("max_fail") or 0)
            if limit and fails >= limit:
                db.execute("UPDATE quests SET status='blocked', updated_at=? WHERE id=?", (db.now(), q["id"]))
                db.event("quest", f"blocked {q['id']} after {fails} fails", identity_id, level="warn")
            else:
                db.execute("UPDATE quests SET status='pending', updated_at=? WHERE id=?", (db.now(), q["id"]))
            pr.end(state, reason=verdict.get("reason", ""), verdict=state)
            db.event("quest", f"{state} {q['id']}: {verdict['reason']}", identity_id,
                     level="warn" if state == verify.UNVERIFIED else "error")
            return {"quest": q["id"], "ok": state != verify.FAILED, "verified": False, "state": state,
                    "reason": verdict["reason"], "fails": fails, "proof": proof, "run": run_id,
                    "next": ["aa quest probe <url> to see what the page actually shows"]}
    except Exception as e:
        db.execute("UPDATE runs SET status='failed', error=?, proof=?, ended_at=? WHERE id=?",
                   (str(e)[:500], json.dumps(proof, default=str), db.now(), run_id))
        # docs/QUESTS.md: a hard failure parks the quest. Count it too, so the
        # fail tally reflects reality instead of sitting at 0 while the template
        # keeps throwing.
        fails = db.bump_fail(q["id"])
        db.execute("UPDATE quests SET status='blocked', updated_at=? WHERE id=?", (db.now(), q["id"]))
        pr.end("failed", reason=str(e)[:200], verdict="failed")
        db.event("quest", f"fail {q['id']} ({fails}x): {e}", identity_id, level="error")
        raise


async def run_daily(identity_id: str, limit: int = 3) -> dict:
    from . import dsl

    # Close any run a dead process left open before deciding what is due, so a
    # corpse from yesterday cannot make today's queue look busy.
    reaped = reap_stale()
    done, failed = [], []
    for q in dsl.next_due(limit):
        if not q.get("daily"):
            continue
        try:
            await run(q, identity_id, headless=config.env_bool("BROWSER_HEADLESS", True))
            done.append(q["id"])
        except Exception as e:  # noqa: BLE001
            failed.append({"id": q["id"], "error": str(e)[:160]})
    return {"done": done, "failed": failed, "reaped": len(reaped)}


def reap_stale(max_age_min: int = 90) -> list[dict]:
    """Close runs left in `running` by a process that died mid-flight.

    A SIGKILL, an OOM kill, or a container restart leaves the row open forever:
    the status display then claims a run is still in progress when nothing is
    running, and the next operator has no way to tell a live run from a corpse.
    Only rows older than `max_age_min` are touched so a genuinely long run is
    never closed underneath itself.
    """
    cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=max_age_min)
              ).isoformat(timespec="seconds")
    stale = db.rows(
        "SELECT id, quest_id, started_at FROM runs WHERE status='running'"
        " AND (ended_at IS NULL OR ended_at='') AND started_at < ?", (cutoff,))
    for r in stale:
        db.execute("UPDATE runs SET status='failed', ended_at=?,"
                   " error=coalesce(error,'') || '[reaped: process ended without closing the run]'"
                   " WHERE id=?", (db.now(), r["id"]))
        db.execute("UPDATE quests SET status='blocked', updated_at=? WHERE id=? AND status='running'",
                   (db.now(), r["quest_id"]))
        db.event("quest", f"reaped stale run #{r['id']} ({r['quest_id']})", level="warn")
    return stale
