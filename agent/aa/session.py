"""Keep logins alive.

Two problems make agents log out constantly: a fresh profile per action, and no
warm-up. v4.1 fixes both — every module shares one profile per identity, and this
module refreshes the sessions that profiles carry.

- `save` / `restore` seal `storage_state` (cookies + localStorage) into the vault, so a
  wiped profile can be rebuilt without re-login.
- `check` visits the platform and answers `ok | logged_out | challenge`.
- `warm` scrolls a real page like a person, which is what keeps rolling sessions fresh.
- `ensure` is the pre-flight a quest runner calls: it never guesses, it reports
  `needs_login` so the caller can park instead of failing halfway.
"""
from __future__ import annotations

import asyncio
import json
import random
import time

from . import config, db, vault
from .jsonio import Denied
from .log import get_logger

log = get_logger("session")

PROFILES = {
    # `data-testid=SideNav_AccountSwitcher_Button` is gone from the 2026 UI.
    # The marker is now checked in `_alive()`: the "Profil" link in the nav (generic, not
    # hardcoded to one handle) + no login button.
    "x": {"url": "https://x.com/home", "ok": ["/home", "data-testid=AppTabBar_Home_Link"]},
    "discord": {"url": "https://discord.com/app", "ok": ["app-mount", "data-list-id=guildsnav"]},
    "telegram": {"url": "https://web.telegram.org/k/", "ok": ["chatlist", "ChatList"]},
    # Gmail 2026 UI (ID locale): its marker is `[gh=cm]` / aria-label "Kotak".
    "gmail": {"url": "https://mail.google.com/mail/u/0/#inbox",
              "ok": ["[gh=cm]", "[aria-label*=Inbox]", "[aria-label*=Kotak]", "div[role=main]"]},
    # myaccount.google.com 2026: `[data-email]` and the English text are gone
    # (ID locale -> "Akun Google"). The markers that survived: the SignOutOptions link
    # (only present when logged in) + the page title "Akun Google".
    "google": {"url": "https://myaccount.google.com/",
               "ok": ['a[href*="SignOutOptions"]', "title=Akun Google"]},
}

STATE = "session-{identity}"


def platforms() -> list[str]:
    return list(PROFILES)


async def _alive(page, name: str) -> bool:
    low = page.url.lower()
    if "/login" in low or "accounts.google.com" in low or "/i/flow/" in low:
        return False
    if name == "x":
        if await page.locator('[data-testid=loginButton], a[href="/login"]').count():
            return False
        # 2026 UI: the Profil link in the nav = session proof; the old testid is dead.
        try:
            n = await page.locator(
                'nav a[aria-label="Profil"], nav a[aria-label="Profile"]').count()
            if n:
                return True
        except Exception:  # noqa: BLE001
            pass
    cfg = PROFILES[name]
    for sel in cfg["ok"]:
        try:
            if sel.startswith("/"):
                if page.url.rstrip("/").endswith(sel):
                    return True
                continue
            if sel.startswith("title="):
                # Page-title marker (used where the locale changes the UI text).
                if sel[6:].lower() in (await page.title()).lower():
                    return True
                continue
            if await page.locator(sel).count():
                return True
        except Exception:  # noqa: BLE001
            continue
    return False


async def check(identity_id: str, name: str, *, headless: bool | None = None, browser=None) -> dict:
    from .browser.engine import Browser

    if name not in PROFILES:
        raise Denied(f"unknown platform {name}")
    own = browser is None
    if own:
        browser = Browser(identity_id, headless=headless)
        await browser.start()
    try:
        b = browser
        out = await b.goto(PROFILES[name]["url"], check_scam=False)
        if out.get("cf") == "blocked":
            return {"platform": name, "state": "challenge", "screenshot": out.get("cf_detail", {}).get("screenshot")}
        await b.human_wait(1.5, 3.0)
        alive = await _alive(b.page, name)
        if alive:
            await warm(identity_id, name, browser=b, _quiet=True)
            # live proof = register into the registry, so `aa social detect`
            # no longer has to open a browser for this platform.
            try:
                register(identity_id, name, None, meta={"via": "check"})
            except Exception:  # noqa: BLE001
                pass
        await save(identity_id, b)
        return {"platform": name, "state": "ok" if alive else "logged_out", "url": b.page.url}
    finally:
        if own:
            await browser.close()


async def warm(identity_id: str, name: str, *, browser=None, _quiet: bool = False) -> dict:
    """Human-ish scroll + dwell. Reuses a browser when one is already open."""
    own = browser is None
    if own:
        from .browser.engine import Browser

        browser = Browser(identity_id)
        await browser.start()
    try:
        page = browser.page
        for _ in range(random.randint(2, 4)):
            await page.mouse.move(random.randint(100, 900), random.randint(100, 700), steps=random.randint(4, 12))
            await page.mouse.wheel(0, random.randint(180, 600))
            await page.wait_for_timeout(random.randint(400, 1100))
        await page.mouse.wheel(0, -random.randint(100, 400))
        await browser.human_wait(1.0, 2.5)
        saved = await save(identity_id, browser)
        # warm without a probe cannot tell whether the session is still alive. A cheap check on
        # the same page lets `warm_all` report the real state.
        alive = await _alive(page, name) if name in PROFILES else True
        db.event("session", f"warm {name} ({'ok' if alive else 'logged_out'})", identity_id)
        return {"platform": name, "warmed": True, "state": "ok" if alive else "logged_out",
                **saved}
    finally:
        if own:
            await browser.close()


async def save(identity_id: str, browser) -> dict:
    try:
        state = await browser.context.storage_state()
    except Exception as e:  # noqa: BLE001
        return {"saved": False, "error": str(e)[:80]}
    blob = {"at": time.time(), "state": state}
    vault.put_secret(STATE.format(identity=identity_id), json.dumps(blob))
    db.event("session", "state saved", identity_id)
    return {"saved": True, "cookies": len(state.get("cookies") or [])}


async def restore(identity_id: str, browser) -> int:
    raw = vault.get_secret(STATE.format(identity=identity_id), "")
    if not raw:
        return 0
    try:
        blob = json.loads(raw)
        cookies = (blob.get("state") or {}).get("cookies") or []
        ttl_days = int(config.env("SESSION_STATE_DAYS", "14"))
        if time.time() - blob.get("at", 0) > ttl_days * 86400:
            return 0
        await browser.context.add_cookies(cookies)
        return len(cookies)
    except Exception as e:  # noqa: BLE001
        log.warning("state restore failed: %s", e)
        return 0


async def ensure(identity_id: str, name: str, *, headless: bool | None = None) -> dict:
    """Pre-flight for quests: ok / needs_login / challenge (never raises for logout)."""
    res = await check(identity_id, name, headless=headless)
    if res["state"] != "ok":
        res["next"] = [f"aa social login {name} --identity {identity_id}"]
    return res


# ---------------------------------------------------------------- detection
# The `identities` table has NO `socials` column. Account status may only be read
# from two real sources: the `socials` table (the registry written by login/probe) and the vault
# (session credentials that can actually be used). The old bug read
# row["socials"] off identities → always empty → every account reported false.

def _vault_evidence(identity_id: str) -> dict[str, str]:
    """Session evidence sealed in the vault, per platform."""
    ev: dict[str, str] = {}
    if vault.get_secret(f"tg:{identity_id}"):
        ev["telegram"] = "telegram StringSession in the vault"
    if vault.get_secret(f"xcookies:{identity_id}"):
        ev["x"] = "auth_token/ct0 cookie in the vault"
    if vault.get_secret(f"dc:{identity_id}"):
        ev["discord"] = "user token in the vault"
    if vault.get_secret(f"imap:{identity_id}"):
        # gmail ONLY. An IMAP app-password proves the inbox, NOT the Google
        # account session — `google` needs its own proof (myaccount.google.com).
        ev["gmail"] = "IMAP app-password in the vault"
    return ev


def register(identity_id: str, platform: str, handle: str | None, *,
             status: str = "active", meta: dict | None = None) -> None:
    """Record an account PROVEN alive into the `socials` registry.

    `status` defaults to "active" — an account that was `stale` recovers automatically on
    the next successful probe (without this, stale sticks forever).
    """
    if platform not in PROFILES:
        raise Denied(f"unknown platform {platform}")
    db.set_social(identity_id, platform, handle or "", status=status, meta=meta or {})
    db.event("session", f"{platform} registered ({status})", identity_id,
             data={"handle": handle or ""})


async def _live_browser(identity_id: str, name: str, headless: bool | None) -> dict:
    from .social import discord, x

    if name == "x":
        try:
            h = await x.whoami_live(identity_id, headless=headless)
            return {"state": "ok" if h.get("handle") else "logged_out", **h}
        except Exception as e:  # noqa: BLE001
            return {"state": "error", "error": f"{type(e).__name__}: {str(e)[:100]}"}
    if name == "discord":
        try:
            return await discord.probe(identity_id, headless=headless)
        except Exception as e:  # noqa: BLE001
            return {"state": "error", "error": f"{type(e).__name__}: {str(e)[:100]}"}
    res = await check(identity_id, name, headless=headless)
    return {"state": res.get("state"), "url": res.get("url")}


def _live_telegram_async(identity_id: str) -> dict:
    from .social import telegram

    try:
        me = asyncio.run(telegram.whoami(identity_id))
        return {"state": "ok", "handle": me.get("username"), "meta": {"id": me.get("id")}}
    except Denied as e:
        return {"state": "logged_out", "error": str(e)[:120]}
    except Exception as e:  # noqa: BLE001
        return {"state": "error", "error": f"{type(e).__name__}: {str(e)[:100]}"}


def _live_gmail_async(identity_id: str) -> dict:
    from .email import imap

    try:
        st = imap.probe(identity_id)
        return {"state": "ok", "handle": st.get("user"), "meta": {"messages": st.get("messages")}}
    except Denied as e:
        return {"state": "logged_out", "error": str(e)[:120]}
    except Exception as e:  # noqa: BLE001
        return {"state": "error", "error": f"{type(e).__name__}: {str(e)[:100]}"}


async def _probe_one(identity_id: str, name: str, headless: bool | None) -> dict:
    """One platform, inside the event loop that already exists (no asyncio.run)."""
    if name == "telegram":
        return await asyncio.to_thread(_live_telegram_async, identity_id)
    if name == "gmail":
        return await asyncio.to_thread(_live_gmail_async, identity_id)
    # `google` = the full Google account -> must go through a browser, not IMAP.
    return await _live_browser(identity_id, name, headless)


async def detect_live(identity_id: str, *, platforms: list[str] | None = None,
                      headless: bool | None = None) -> dict:
    """Async version of detect(live=True) — use this from inside an event loop."""
    iid = db.identity(identity_id)["id"]
    names = [p for p in (platforms or list(PROFILES)) if p in PROFILES]
    results: dict[str, dict] = {}
    for name in names:
        results[name] = await _probe_one(iid, name, headless)
    # base MUST use the same filter — otherwise `platforms=["x"]` still
    # returns all five platforms (bug: the sync vs async filter was inconsistent).
    return _apply_detect(iid, results, live=True, base=_base_accounts(iid, platforms))


def _base_accounts(identity_id: str, platforms: list[str] | None = None) -> list[dict]:
    """Status from the registry + vault only (no network)."""
    reg = db.socials_of(identity_id)
    ev = _vault_evidence(identity_id)
    email = (db.email_of(identity_id) or {}).get("address")
    names = [p for p in (platforms or list(PROFILES)) if p in PROFILES]
    accounts: list[dict] = []
    for name in names:
        row = reg.get(name) or {}
        sources = []
        if row:
            sources.append("registry")
        if name in ev:
            sources.append("vault")
        linked = bool(sources)
        accounts.append({
            "platform": name,
            "linked": linked,
            "handle": row.get("handle") or (email if name in ("gmail", "google") else None),
            "status": row.get("status") or ("active" if linked else "missing"),
            "evidence": ev.get(name),
            "source": "+".join(sources) or None,
        })
    return accounts


def detect(identity_id: str, *, live: bool = False, platforms: list[str] | None = None,
           headless: bool | None = None) -> dict:
    """The single source of truth: which accounts really exist for this identity.

    Without `live`: the `socials` registry + vault (cheap, no browser launch).
    With `live`: actually opens the platform, then registers the result.
    """
    ident = db.identity(identity_id)
    iid = ident["id"]
    accounts = _base_accounts(iid, platforms)
    email = (db.email_of(iid) or {}).get("address")

    if live:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            results = {}
            for acc in accounts:
                results[acc["platform"]] = asyncio.run(
                    _probe_one(iid, acc["platform"], headless))
        else:
            raise Denied("detect(live=True) called from inside an event loop — "
                         "use `await session.detect_live(...)`")
        return _apply_detect(iid, results, live=True, base=accounts,
                             label=ident.get("label"), email=email)

    return _apply_detect(iid, {}, live=False, base=accounts,
                         label=ident.get("label"), email=email)


def _apply_detect(identity_id: str, results: dict[str, dict], *, live: bool,
                  base: list[dict] | None = None, label: str | None = None,
                  email: str | None = None) -> dict:
    """Gabungkan hasil probe ke registry lalu bangun laporan akhir."""
    if base is None:
        base = _base_accounts(identity_id)
    accounts = base
    for acc in accounts:
        name = acc["platform"]
        res = results.get(name)
        if not res:
            continue
        state = res.get("state")
        acc["live"] = state
        acc["live_detail"] = {k: v for k, v in res.items() if k != "state"}
        if state == "ok":
            acc["linked"] = True
            acc["status"] = "active"
            acc["handle"] = res.get("handle") or acc["handle"]
            acc["source"] = "+".join(filter(None, [acc["source"], "live"]))
            register(identity_id, name, acc["handle"], meta=res.get("meta") or {})
        elif state == "logged_out" and acc["linked"]:
            acc["status"] = "stale"
            # Persist it so the next `detect` (without --live) no longer
            # reports a dead account as active. The handle is kept: only the
            # session went stale, not the account identity.
            try:
                db.set_social(identity_id, name, acc["handle"] or "", status="stale",
                              meta={"stale_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")})
            except Exception:  # noqa: BLE001
                pass

    linked = [a["platform"] for a in accounts if a["linked"] and a["status"] != "stale"]
    return {
        "identity": identity_id,
        "label": label,
        "email": email,
        "accounts": accounts,
        "linked": linked,
        "missing": [a["platform"] for a in accounts if not a["linked"]],
        "stale": [a["platform"] for a in accounts if a["status"] == "stale"],
        "state_blob": bool(vault.get_secret(STATE.format(identity=identity_id), "")),
        "live": live,
    }


def status(identity_id: str) -> list[dict]:
    """Legacy shape (list) — kept for old callers; the contents come from detect()."""
    d = detect(identity_id)
    rows = [{"platform": a["platform"], "linked": a["linked"], "handle": a["handle"],
             "status": a["status"], "evidence": a["evidence"],
             "action": "warm" if a["linked"] else f"aa social login {a['platform']}"}
            for a in d["accounts"]]
    return rows + [{"state_blob": d["state_blob"]}]


async def warm_all(identity_id: str, *, headless: bool | None = None) -> list[dict]:
    """Warm every registered browser session, then record the outcome.

    Non-browser platforms (telegram/gmail/google) are skipped — they have no browser
    session to warm. The probe result is used to mark `stale`.
    """
    iid = db.identity(identity_id)["id"]
    names = [p for p in db.socials_of(iid)
             if p in PROFILES and p not in ("telegram", "gmail", "google")]
    out = []
    for name in names:
        try:
            out.append(await warm(iid, name, headless=headless))
        except Denied as e:
            out.append({"platform": name, "error": str(e)[:120]})
        await asyncio.sleep(random.uniform(3, 8))
    # The last warm trace is stored so autopilot can tell "never warmed"
    # apart from "warmed but failed".
    try:
        # kv_set already does its own json.dumps — send a dict, not a string.
        db.kv_set(f"warm:{iid}", {
            "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "platforms": {r.get("platform"): r.get("state") or r.get("error") for r in out},
        })
    except Exception:  # noqa: BLE001
        pass
    return out
