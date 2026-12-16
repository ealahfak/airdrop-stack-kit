#!/usr/bin/env python3
"""hat-probe — F7a: automatic probe of candidate cards (no-agent cron).

Take at most 2 S/A `new` cards not yet probed + a non-infra link →
aa quest probe (read-only: goto + snapshot) → store the result in settings
template_probe:<id> → rough classification (form-only/wallet/dead/blocked/ambiguous) →
group thread 9 notification. Escalate to Hermes agent-mode after 2 ambiguous runs.
Guards: llm_func_probe flag, max 2/run, dead = once, skip if exec_lock is held.
"""
import json
import os
import re
import sqlite3
import subprocess
import sys
import urllib.request
from datetime import datetime, timezone

DB = os.environ.get("HAT_DB", "./data/airdrop.db")
AA_BIN = "aa"
# Default 2/run so the 2-hour cron never collides with hat-exec. Override
# HAT_PROBE_MAX for a mass reprobe after a classifier fix.
MAX_CARDS = int(os.environ.get("HAT_PROBE_MAX", "2"))
# Cards that MUST be re-probed even if they already have a template_probe — used
# after a classifier fix, so a stale wrong verdict does not stick.
# Example: HAT_PROBE_FORCE=90,42
FORCE_IDS = {int(x) for x in os.environ.get("HAT_PROBE_FORCE", "").replace(" ", "").split(",") if x}
PROBE_TIMEOUT = 120
INFRA_ROOTS = {"x", "twitter", "t", "telegram", "discord", "github", "medium", "mirror",
               "youtu", "youtube", "opensea", "galxe", "zealy", "layer3", "questn",
               "linktr", "notion", "gitbook", "reddit", "instagram"}


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def setting(db, key, default=""):
    row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row[0] if row else default


def send_tg(text):
    if os.environ.get("HAT_SKIP_NOTIFY") == "1":
        return
    try:
        env = {}
        for line in open("./.env.local"):
            m = re.match(r"^([A-Z_]+)=(.*)$", line.strip())
            if m:
                env[m.group(1)] = m.group(2)
        payload = {"chat_id": env["TELEGRAM_CHAT_ID"], "text": text[:4000], "parse_mode": "HTML"}
        if env.get("TELEGRAM_THREAD_ID"):
            payload["message_thread_id"] = int(env["TELEGRAM_THREAD_ID"])
        req = urllib.request.Request(f"https://api.telegram.org/bot{env['TELEGRAM_BOT_TOKEN']}/sendMessage",
                                     data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=15)
    except Exception:
        pass


def is_infra(u: str) -> bool:
    try:
        from urllib.parse import urlparse
        h = (urlparse(u).hostname or "").lower()
    except Exception:
        return True
    if re.search(r"(^|[.\-])(bridge|faucet|explorer|scan|rpc|docs?)([.\-]|$)", h):
        return True
    root = h.split(".")[-2:-1][0] if "." in h else h
    return root in INFRA_ROOTS


# Tags a user can actually fill in. `fields` from the aa snapshot holds ALL
# interactive elements including <a> — 25 navigation anchors were once counted as
# form fields, so a 404 page was classified "form-only" (make.fun case #42).
INPUT_TAGS = {"input", "textarea", "select"}

# A form holding only ONE email box = newsletter/subscribe, not a way to join the
# program. Such pages used to be tagged "form-only" and slipped into the ACC queue.
EMAIL_HINTS = ("email", "e-mail", "surel", "mail")
NEWSLETTER_HINTS = ("newsletter", "subscribe", "berlangganan", "langganan", "updates",
                    "stay in the loop", "notify me", "kabari", "buletin")


def _is_newsletter(probe: dict) -> bool:
    """True if the only fillable field is an email for a subscription."""
    fields = _real_fields(probe)
    if len(fields) != 1:
        return False
    f = fields[0]
    blob = " ".join(str(f.get(k) or "") for k in ("type", "label", "name", "placeholder", "id")).lower()
    if not any(h in blob for h in EMAIL_HINTS):
        return False
    page = ((probe.get("title") or "") + " " + (probe.get("text") or "")[:600]).lower()
    return any(h in page for h in NEWSLETTER_HINTS)


# A page that mentions wallet but has NO connect button = a wallet product page
# (feature description), not a connection gate. Real case: tracsystems.io/tap-wallet
# ("TAP Wallet - Bitcoin DeFi") tagged wallet-page while nothing was clickable.
CONNECT_HINTS = ("connect wallet", "connect your wallet", "hubungkan wallet", "connect a wallet",
                 "link wallet", "tautkan wallet", "connect-wallet", "wallet connect")


def _has_connect(probe: dict) -> bool:
    """A REAL wallet-connect invitation.

    First source = interactive elements (a "Connect wallet" button). Page text
    is only used when there are no elements at all: long pages like the
    GenLayer portal carry a "Connect wallet" anchor in the navbar (25 anchors) so
    the element is not a button, while the TAP Wallet product page writes
    "connect your wallet" in a marketing paragraph with no button at all. Reading
    text first got both of them tagged wrong. Elements first, text as fallback.
    """
    fields = [f for f in (probe.get("fields") or []) if isinstance(f, dict)]
    blob = " ".join(str(f.get("label") or "") + " " + str(f.get("name") or "") for f in fields).lower()
    if any(h in blob for h in CONNECT_HINTS):
        return True
    if fields:
        return False
    text = (probe.get("text") or "").lower()
    return any(h in text for h in CONNECT_HINTS)


# A search box is not a signup form. The make.fun home page has a single
# `Search make.fun` input and was once classified "form-only" — though there is
# nothing to fill in to join the program.
SEARCH_HINTS = ("search", "cari", "find", "query", "filter")


def _is_search(f: dict) -> bool:
    if (f.get("type") or "").lower() == "search":
        return True
    blob = (str(f.get("label") or "") + " " + str(f.get("name") or "") + " "
            + str(f.get("placeholder") or "") + " " + str(f.get("id") or "")).lower()
    return any(h in blob for h in SEARCH_HINTS)


def _real_fields(probe: dict) -> list[dict]:
    """Fields that can be filled to join the program. Anchors/buttons/search are not."""
    out = []
    for f in probe.get("fields") or []:
        if not isinstance(f, dict):
            continue
        tag = (f.get("tag") or "").lower()
        if tag in INPUT_TAGS and not _is_search(f):
            out.append(f)
    return out


def _is_dead(probe: dict) -> bool:
    """Page does not exist — check the title FIRST.

    The make.fun probe returns title "Page not found | make.fun" and text
    "This page does not exist", but `text[:200]` holds the navigation header
    ("make.fun / Theme: System / Sign in ...") so a 404 check over the first 200
    chars misses. The title is the most reliable signal.
    """
    title = (probe.get("title") or "").lower()
    text = (probe.get("text") or "").lower()
    if any(k in title for k in ("404", "not found", "page not found", "does not exist",
                                "tidak ditemukan", "halaman tidak")):
        return True
    if any(k in text for k in ("this page does not exist", "page not found",
                               "404 not found", "halaman tidak ditemukan")):
        return True
    head = text[:200]
    return "404" in head or "not found" in head


def classify(probe: dict) -> str:
    """Rough classification without an LLM."""
    if not probe:
        return "dead"
    cf = probe.get("cf")
    text = (probe.get("text") or "").lower()
    if cf and cf not in ("clear", ""):
        return "cf-blocked"
    # An EMPTY snapshot (zero elements, zero text, zero title) = the probe failed to
    # capture the page, NOT a dead page. Real case: survey.zohopublic.com.cn
    # returned HTTP 200 (15 KB) but the aa snapshot was empty — once tagged "dead".
    # A dead page always has a title ("Page not found") or text.
    if not text and not (probe.get("title") or "").strip() and not (probe.get("fields") or []):
        return "ambiguous"
    # dead BEFORE the field check: a 404 page still has navigation anchors
    if not text or _is_dead(probe):
        return "dead"
    # Wallet detection uses ALL interactive elements: a "Connect Wallet" button
    # is a <button>, not a fillable field — looking only at inputs drops a
    # wallet page into "ambiguous".
    # Wallet only when there is a connect INVITATION (elements first, text fallback).
    # Merely the word "wallet" in a product page title is not a connection gate.
    if _has_connect(probe):
        return "wallet-page"
    fields = _real_fields(probe)
    if fields:
        # One email box + the word "subscribe/newsletter" = a subscription, not a program.
        return "newsletter-only" if _is_newsletter(probe) else "form-only"
    return "ambiguous"


# ── infra URL → project URL resolver ────────────────────────────────────────
# Airdrop-channel cards often carry ONLY an x.com/t.me link. `is_infra()`
# discards that link, so those cards were never probed and never left any
# trace — silently lost from the pipeline (22 cards as of 30 Nov).
# The resolver reads the post body itself (read-only, zero session, zero
# browser) and takes the project URL mentioned inside it.
RESOLVE_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
# Hosts that can never be a program destination. The difference from is_infra():
# is_infra() decides "may this be probed or not", NOISE decides "is it worth
# returning as a resolve result or not".
RESOLVE_NOISE = re.compile(
    r"(^|\.)(x|twitter|t|telegram|discord|github|medium|mirror|youtu|youtube|"
    r"opensea|galxe|zealy|layer3|questn|linktr|notion|gitbook|reddit|instagram|"
    r"google|apple|pbs\.twimg|twimg|t\.co|bit\.ly|telegram\.org|tg\.dev|"
    r"telesco\.pe|cdn[0-9]*\.telesco\.pe)(\.|$)", re.I)


def _http_get(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": RESOLVE_UA,
                                               "Accept": "application/json,text/html"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.read().decode("utf-8", "replace")


def _resolve_clean(urls) -> list:
    out = []
    for u in urls:
        if not isinstance(u, str):
            continue
        u = u.rstrip(".,;)")
        try:
            from urllib.parse import urlparse
            h = (urlparse(u).hostname or "").lower()
        except Exception:
            continue
        if not h or RESOLVE_NOISE.search(h):
            continue
        if u not in out:
            out.append(u)
    return out


def resolve_infra_url(url: str) -> dict | None:
    """x.com/<user>/status/<id> or t.me/<chan>/<msg> → {text, urls, author}.

    Returns None if it is not a readable URL or no project URL was found.
    Media (pic.x.com / t.co to /video/1) is dropped: an attachment, not a destination.
    """
    m = re.search(r"(?:x|twitter)\.com/[^/]+/status(?:es)?/(\d+)", url)
    if m:
        tid = m.group(1)
        try:
            d = json.loads(_http_get(
                f"https://cdn.syndication.twimg.com/tweet-result?id={tid}&lang=en&token=a"))
        except Exception:
            return None
        urls = []
        ent = d.get("entities") or {}
        for x in (ent.get("urls") or []):
            if x.get("expanded_url"):
                urls.append(x["expanded_url"])
        urls += re.findall(r"https?://[^\s<>\"\)]+", d.get("text") or "")
        clean = _resolve_clean(urls)
        if not clean:
            return None
        return {"text": d.get("text") or "", "urls": clean,
                "author": (d.get("user") or {}).get("screen_name") or "", "via": "x"}

    # Telegram Mini App: t.me/<bot>/<app>?startapp=... or t.me/<bot>/app
    # This is the program's entry door, but NOT a web page — a browser probe
    # cannot open it. Returned as a special kind so the card still
    # gets a verdict (previously: silently dropped, zero trace).
    if re.match(r"https?://t\.me/[A-Za-z0-9_]+/(?:[A-Za-z0-9_]+\?startapp=|[A-Za-z0-9_]*app\b)", url):
        return {"text": "", "urls": [], "author": "", "via": "t.me", "kind": "mini-app"}

    m = re.match(r"https?://t\.me/([A-Za-z0-9_]+)/(\d+)", url)
    if m:
        chan, mid = m.group(1), m.group(2)
        try:
            html = _http_get(f"https://t.me/{chan}/{mid}?embed=1&mode=tme")
        except Exception:
            return None
        txt = ""
        mt = re.search(r"tgme_widget_message_text[^>]*>(.*?)</div>", html, re.S)
        if mt:
            txt = re.sub(r"<br\s*/?>", "\n", mt.group(1))
            txt = re.sub(r"<[^>]+>", "", txt)
            txt = txt.replace("&amp;", "&")
        clean = _resolve_clean(re.findall(r'https?://[^\s<>"\'\)]+', html))
        if not clean:
            return None
        return {"text": txt.strip(), "urls": clean, "author": chan, "via": "t.me"}
    return None


def resolve_card_urls(links: list) -> tuple:
    """Find a project URL from the card's infra links. Returns (url, meta) or ("", None)."""
    for u in links:
        if not isinstance(u, str) or not u.startswith("http") or not is_infra(u):
            continue
        got = resolve_infra_url(u)
        if got and got.get("urls"):
            return got["urls"][0], got
        if got and got.get("kind"):
            return "", got  # e.g. mini-app: there is a destination, but not a web page
    return "", None


def probe_card(card_id: int, url: str) -> dict:
    env = dict(os.environ, DISPLAY=":99", AIRDROP_HOME="./data/aa-home")
    try:
        r = subprocess.run([AA_BIN, "quest", "probe", url, "--identity", "executor1"],
                           capture_output=True, text=True, timeout=PROBE_TIMEOUT, env=env)
        out = r.stdout
    except subprocess.TimeoutExpired:
        return {}
    # P1-9: it used to look for exactly '{\n  "ok"' (2-space indent) — an aa envelope
    # indent change = permanently blind probe. Now: try every '{' at line start, from the end.
    dec = json.JSONDecoder()
    for i in range(len(out) - 1, -1, -1):
        if out[i] == "{" and (i == 0 or out[i - 1] == "\n"):
            try:
                d, _ = dec.raw_decode(out[i:])  # ignore anything after the object
            except ValueError:
                continue
            if isinstance(d, dict) and "ok" in d:
                return d.get("data") or {}
    return {}


def main() -> int:
    db = sqlite3.connect(DB, timeout=15)
    db.execute("PRAGMA busy_timeout=5000")
    try:
        if setting(db, "llm_enabled") != "1":
            return 0
        if setting(db, "llm_func_probe", "0") != "1":
            return 0
        # anti-collision with hat-exec — an execution is running = skip this run
        lock = float(setting(db, "exec_lock", "0") or 0)
        if lock and (db_locked_recently(lock)):
            return 0

        rows = db.execute(
            "SELECT id, name, links_json FROM opportunities "
            "WHERE tier IN ('S','A') AND status='new' "
            "AND (llm_evaluated IS NULL OR llm_evaluated != 'rejected')").fetchall()
        cands = []
        pending = []  # destination exists but cannot be probed (mini-app / bot-only)
        reprobed = []  # old verdict discarded because the card links changed
        for cid, name, lj in rows:
            forced = cid in FORCE_IDS
            links = json.loads(lj or "[]")
            good = [u for u in links if isinstance(u, str) and u.startswith("http") and not is_infra(u)]
            if not forced and (setting(db, f"template_probe:{cid}") or setting(db, f"probe_escalate:{cid}")):
                # The `no-target`/`mini-app` verdict was born from the LINK STATE at
                # that moment, not from the page. If the card later gets a real
                # project link (rescore/merge/edit), the old verdict is no longer a
                # reason to skip it — without this the card is locked forever.
                stale = False
                if good:
                    try:
                        prev = json.loads(setting(db, f"template_probe:{cid}") or "{}")
                    except ValueError:
                        prev = {}
                    stale = prev.get("verdict") in ("no-target", "mini-app")
                if not stale:
                    continue  # already probed / already escalated — do not loop every run
                reprobed.append(f"♻️ {name}: old verdict (no-target/mini-app) dropped — the card now has a real link")
            resolved_from = None
            unresolved = None
            if not good:
                # A card with only infra links (x.com/t.me) was never probed
                # and left no trace at all. Read the post body,
                # take the project URL mentioned inside it.
                url, meta = resolve_card_urls(links)
                if url:
                    good = [url]
                    resolved_from = meta
                elif meta and meta.get("kind") == "mini-app":
                    # A destination exists, but the door is a Telegram Mini App — not a
                    # web page. Without this branch the card vanishes with no verdict.
                    unresolved = "mini-app"
                elif forced:
                    # Forced reprobe: a card whose URLs are all infra may still be
                    # checked (e.g. an OpenSea collection page) — take the first link.
                    good = [u for u in links if isinstance(u, str) and u.startswith("http")]
                else:
                    # Post read successfully but it mentions no project URL at all
                    # (announcement / media only). Such cards used to vanish silently;
                    # now they get an honest "no-target" verdict.
                    unresolved = "no-target"
            if good:
                cands.append((cid, name, good[0], resolved_from))
            elif unresolved:
                pending.append((cid, name, unresolved))
        if not cands and not pending:
            return 0

        results = []
        for cid, name, url, resolved_from in cands[:MAX_CARDS]:
            # escalation: count previous probes
            prev = setting(db, f"probe_count:{cid}", "0")
            n_prev = int(prev or 0)
            data = probe_card(cid, url)
            verdict = classify(data)
            n_new = n_prev + 1
            record = {"verdict": verdict, "probed_at": now_iso(), "url": url,
                      "title": (data.get("title") or "")[:80],
                      # `fields` = FILLABLE fields (not 25 navbar anchors).
                      # The raw number is stored separately so it does not mislead.
                      "fields": len(_real_fields(data)),
                      "elements": len(data.get("fields") or []),
                      "cf": data.get("cf"), "n_probe": n_new,
                      "screenshot": (data.get("screenshot") or "").split("/")[-1]}
            if resolved_from:
                # Trace: this URL was resolved from the post, not the card's original
                # link. Without this, the verdict looks like it was probed from the card link.
                record["resolved_from"] = {"via": resolved_from.get("via"),
                                           "author": resolved_from.get("author"),
                                           "text": (resolved_from.get("text") or "")[:200]}
            # escalate after 2 ambiguous results
            if verdict == "ambiguous" and n_new >= 2:
                record["escalated"] = True
                db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                           (f"probe_escalate:{cid}", json.dumps(record)))
                # One card = one verdict. Without this delete, the old template_probe
                # (e.g. wallet-page) is still read by the UI while the card is escalated
                # — card #90 once held two states at the same time.
                db.execute("DELETE FROM settings WHERE key=?", (f"template_probe:{cid}",))
                send_tg(f"🧩 <b>{name}</b> hard to map automatically (2 ambiguous probes) — "
                        f"ask the Hermes agent for a template map. Card #{cid}.")
            else:
                db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                           (f"template_probe:{cid}", json.dumps(record)))
                db.execute("DELETE FROM settings WHERE key=?", (f"probe_escalate:{cid}",))
            db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                       (f"probe_count:{cid}", str(n_new)))
            db.commit()
            results.append(f"🔍 {name}: {verdict}" + (" (escalated → Hermes)" if record.get("escalated") else ""))

        for cid, name, kind in pending:
            prev = setting(db, f"probe_count:{cid}", "0")
            note = ("the program destination opens only through a Telegram Mini App/bot — "
                    "not a web page, cannot be probed headless") if kind == "mini-app" else \
                   ("the source post mentions no project URL — there is no page to probe")
            record = {"verdict": kind, "probed_at": now_iso(), "url": "",
                      "title": "", "fields": 0, "elements": 0, "cf": None,
                      "n_probe": int(prev or 0) + 1, "note": note}
            db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                       (f"template_probe:{cid}", json.dumps(record)))
            db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                       (f"probe_count:{cid}", str(record["n_probe"])))
            db.commit()
            results.append(f"📱 {name}: {kind}" if kind == "mini-app"
                           else f"🔗 {name}: {kind} (post without a project URL)")

        results = reprobed + results

        if results and os.environ.get("HAT_SKIP_NOTIFY") != "1":
            send_tg("🔍 hat-probe:\n" + "\n".join(results))
        print("\n".join(results))  # cron output (silent if empty)
        return 0
    finally:
        db.close()


def db_locked_recently(lock_ts: float, ttl=900) -> bool:
    import time
    return (time.time() - lock_ts) < ttl


if __name__ == "__main__":
    from hat_common import mark
    rc = main()
    mark("probe", rc == 0, f"rc={rc}")
    sys.exit(rc)
