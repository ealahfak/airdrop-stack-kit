#!/usr/bin/env python3
"""hat-eval — F6b: LLM tier evaluation for Opportunity cards (no-agent cron).

Take at most 3 tier='B' cards whose llm_evaluated IS NULL → LLM provider-a 2x vote
(temperature 0) → verdict:
  S/A  → verifyClaims the claims (fact-check) → UPDATE tier + notify group thread 9
  B    → tier unchanged, mark llm_evaluated='voted'
  reject (2 votes say it is not an opportunity) → status='skip' + outcome='llm-reject'
         + record eval_reject:<day> (audit noteReject, v1 pattern)
Guards: llm_func_eval flag, shared llm_breaker_fails breaker, fail-open,
S/A cards from buzz are NOT downgraded.

Env: HAT_DB, HAT_SKIP_NOTIFY=1 (silent test).
"""
import json
import os
import re
import sqlite3
import sys
import urllib.request
sys.path.insert(0, './scripts')
from provider_chain import call_llm_chain
from datetime import datetime, timezone

DB = os.environ.get("HAT_DB", "./data/airdrop.db")
MAX_CARDS = 3
TIMEOUT_LLM = 240
TIER_RANK = {"S": 3, "A": 2, "B": 1, "C": 0}



def flag_db(db_key: str, default: str = "") -> str:
    try:
        import sqlite3 as _sq
        c = _sq.connect(f"file:{os.environ.get('HAT_DB', './data/airdrop.db')}?mode=ro", uri=True, timeout=5)
        r = c.execute("SELECT value FROM settings WHERE key=?", (db_key,)).fetchone()
        c.close()
        return (r[0] if r and r[0] else default)
    except Exception:
        return default

MODEL = flag_db("llm_model", "deepseek-v4-flash")

def now_iso():
    return datetime.now(timezone.utc).isoformat()


def load_env(path):
    env = {}
    for line in open(path):
        m = re.match(r"^([A-Z_]+)=(.*)$", line.strip())
        if m:
            env[m.group(1)] = m.group(2)
    return env


def setting(db, key, default=""):
    row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row[0] if row else default


def bump_breaker(db):
    n = int(setting(db, "llm_breaker_fails", "0") or 0) + 1
    db.execute("INSERT INTO settings(key,value) VALUES('llm_breaker_fails',?) "
               "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(n),))
    db.commit()
    if n >= 10:
        notify(db, f"🚨 LLM BREAKER TRIP ({n} fails) — hat-eval berhenti. Reset manual di Setelan.")


def note_reject(db, name: str, reason: str):
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    key = f"eval_reject_{day}"
    try:
        cur = json.loads(setting(db, key, "{}") or "{}")
    except ValueError:
        cur = {}
    entries = cur.get("last", [])
    entries.append({"name": name[:60], "reason": (reason or "")[:100]})
    db.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (key, json.dumps({"n": cur.get("n", 0) + 1, "last": entries[-20:]})))
    db.commit()


def llm_once(card: dict):
    """One evaluation call through the provider chain. Return the verdict dict / None."""
    provider = flag_db("llm_provider", "provider-a")
    model = flag_db("llm_model") or "deepseek-v4-flash"
    system = (
        "You triage crypto airdrop finder-group messages. Decide: is this a REAL airdrop opportunity "
        "worth farming? Mark it 'rejected' if it is spam/scam/giveaway-with-no-quest/news-only/recap/ "
        "a CEX listing ad with no actionable quest. Tier: S = major confirmed airdrop with strong signals "
        "(confirmed funding, big follower count, urgent deadline), A = solid real opportunity, "
        "B = minor/uncertain but plausible. Extract: name (short project name), link (main task URL), "
        "quest_type, effort, reasons (short Indonesian), funding, tokenomics, x_followers (empty string if unknown). "
        'Return STRICT JSON: {"opportunity": bool, "name": str, "tier": "S"|"A"|"B", "quest_type": str, '
        '"effort": str, "reasons": str, "funding": str, "tokenomics": str, "x_followers": str, '
        '"reject_reason": str (only when opportunity=false)}'
    )
    user = f"Message:\n{(card.get('body') or '')[:1800]}\nLinks: {json.dumps(card.get('links') or [])[:400]}"
    txt, used = call_llm_chain(provider, model,
                               [{"role": "system", "content": system},
                                {"role": "user", "content": user}],
                               max_tokens=5000, timeout=TIMEOUT_LLM)
    if not txt:
        return None
    s_, e_ = txt.find("{"), txt.rfind("}")
    if s_ == -1 or e_ <= s_:
        return None
    return json.loads(txt[s_:e_ + 1])


def verify_claims(card: dict, verdict: dict):
    """Fact-check S/A claims (v1 pattern): 1 call through the chain, empty values stay empty."""
    provider = flag_db("llm_provider", "provider-a")
    model = flag_db("llm_model") or "deepseek-v4-flash"
    system = (
        "Verify these claims about a crypto project against the page content. For each claim "
        "(funding, tokenomics, x_followers): keep the value if confirmed, correct if wrong, "
        "empty string if not verifiable. NEVER invent numbers. "
        'Return STRICT JSON: {"funding": str, "tokenomics": str, "x_followers": str, "name": str}'
    )
    user = (f"Project: {verdict.get('name','')}\nClaims: {json.dumps({k: verdict.get(k,'') for k in ('funding','tokenomics','x_followers')})}\n"
            f"Page content:\n{(card.get('body') or '')[:1500]}")
    txt, used = call_llm_chain(provider, model,
                               [{"role": "system", "content": system},
                                {"role": "user", "content": user}],
                               max_tokens=3000, timeout=TIMEOUT_LLM)
    if not txt:
        return None  # fail-open: claims stay as the verdict had them
    s_, e_ = txt.find("{"), txt.rfind("}")
    return json.loads(txt[s_:e_ + 1]) if s_ != -1 else None


def notify(db, text: str):
    if os.environ.get("HAT_SKIP_NOTIFY") == "1":
        return
    try:
        env = load_env("./.env.local")
        payload = {"chat_id": env["TELEGRAM_CHAT_ID"], "text": text[:4000], "parse_mode": "HTML"}
        if env.get("TELEGRAM_THREAD_ID"):
            payload["message_thread_id"] = int(env["TELEGRAM_THREAD_ID"])
        req = urllib.request.Request(f"https://api.telegram.org/bot{env['TELEGRAM_BOT_TOKEN']}/sendMessage",
                                     data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=15)
    except Exception:
        pass


def main() -> int:
    db = sqlite3.connect(DB, timeout=15)
    db.execute("PRAGMA busy_timeout=5000")
    try:
        if setting(db, "llm_enabled") != "1":
            return 0
        if setting(db, "llm_func_eval", "0") != "1":
            return 0
        if int(setting(db, "llm_breaker_fails", "0") or 0) >= 10:
            return 0

        # additive migration: llm_evaluated column (idempotent)
        cols = [c[1] for c in db.execute("PRAGMA table_info(opportunities)")]
        if "llm_evaluated" not in cols:
            db.execute("ALTER TABLE opportunities ADD COLUMN llm_evaluated TEXT")
            db.commit()

        rows = db.execute(
            "SELECT id, name, tier, body, links_json FROM opportunities "
            "WHERE tier='B' AND status='new' AND llm_evaluated IS NULL "
            "ORDER BY created_at DESC LIMIT ?", (MAX_CARDS,)).fetchall()
        if not rows:
            return 0

        fails = 0
        for cid, name, tier, body, links_json in rows:
            card = {"body": body, "links": json.loads(links_json or "[]")}
            try:
                a = llm_once(card)
                b = llm_once(card)
            except Exception as e:
                bump_breaker(db)
                fails += 1
                print(f"🚨 hat-eval: LLM failed for {name} — {type(e).__name__}")
                continue
            if not a and not b:
                bump_breaker(db)
                fails += 1
                continue

            said_no = [v for v in (a, b) if v and v.get("opportunity") is False]
            if not a and not b:  # can't happen — guarded above
                continue
            if a and not a.get("opportunity") and b and not b.get("opportunity"):
                reason = (said_no[0].get("reject_reason") or "not an opportunity") if said_no else ""
                note_reject(db, name, reason)
                db.execute("UPDATE opportunities SET status='skip', outcome='llm-reject', "
                           "llm_evaluated='rejected' WHERE id=?", (cid,))
                db.commit()
                print(f"[hat-eval] {name}: REJECT — {reason[:60]}")
                continue

            verdict = a or b
            v_tier = verdict.get("tier") if verdict.get("tier") in TIER_RANK else "B"
            if a and b:
                va, vb = a.get("tier"), b.get("tier")
                if va in TIER_RANK and vb in TIER_RANK and TIER_RANK[va] < TIER_RANK[vb]:
                    v_tier = va  # conservative: take the lower tier

            if v_tier in ("S", "A"):
                verified = verify_claims(card, verdict)
                if verified:
                    verdict = {**verdict, **{k: verified.get(k, "") for k in ("funding", "tokenomics", "x_followers")}}
                db.execute("UPDATE opportunities SET tier=?, llm_evaluated='voted' WHERE id=?", (v_tier, cid))
                db.commit()
                notify(db, (f"<b>🔺 TIER UP (LLM) — {name}</b>\n"
                            f"B → <b>{v_tier}</b>\n"
                            f"Reason: {(verdict.get('reasons') or '')[:200]}\n"
                            f"💰 {verdict.get('funding','—')} · 🪙 {verdict.get('tokenomics','—')} · 𝕏 {verdict.get('x_followers','—')}"))
                print(f"[hat-eval] {name}: B → {v_tier}")
            else:
                db.execute("UPDATE opportunities SET llm_evaluated='voted' WHERE id=?", (cid,))
                db.commit()
                print(f"[hat-eval] {name}: stays B")

        if fails == 0:
            # all succeeded — reset the breaker
            if setting(db, "llm_breaker_fails", "0") != "0":
                db.execute("UPDATE settings SET value='0' WHERE key='llm_breaker_fails'")
                db.commit()
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    from hat_common import mark
    rc = main()
    mark("eval", rc == 0, f"rc={rc}")
    sys.exit(rc)
