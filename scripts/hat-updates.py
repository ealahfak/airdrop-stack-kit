#!/usr/bin/env python3
"""hat-updates — F10a: work-project update info (2x/day).

For each project with status='active': find NEW messages in the 10 whitelisted groups
that mention the project name (past the watermark) → LLM synthesizes what matters to
the farmer → store settings update:<project_id> (append, max 10) + watermark.
Guards: llm_func_updates flag, max 3 projects/run, no new messages = no call,
shared breaker, fail-open.
"""
import json
import os
import re
import sqlite3
import sys
import urllib.request
from datetime import datetime, timezone

DB = os.environ.get("HAT_DB", "./data/airdrop.db")
MAX_PROJECTS = 3
MAX_TOKENS = 2000
# FIX: 240s x chain = longer than the cron interval -> runs pile up. 75s is enough.
TIMEOUT_LLM = 110
GENERIC = set("""airdrop blockchain chain network protocol foundation finance official testnet mainnet
quest labs lab dao the and app new token coin crypto quantum exchange model action gtd wl fcfs nft
mint season drop free claim reward rewards points task tasks waitlist whitelist presale tge og alpha
spot allocation snapshot listing launch live farm farming eligible eligibility galxe zealy layer3
campaign beta giveaway hold phase price round sale stake staking""".split())


def setting(db, key, default=""):
    row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row[0] if row else default


def bump_breaker(db):
    n = int(setting(db, "llm_breaker_fails", "0") or 0) + 1
    db.execute("INSERT INTO settings(key,value) VALUES('llm_breaker_fails',?) "
               "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(n),))
    db.commit()
    if n >= 10:
        send_tg(db, f"🚨 LLM BREAKER TRIP ({n} fails) — hat-updates stopped. Reset manually.")


def send_tg(db, text):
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


def name_tokens(name: str):
    out = set()
    for w in re.findall(r"[a-z0-9]{2,}", name.lower()):
        if w not in GENERIC and len(w) >= 2:
            out.add(w)
    return sorted(out)[:3]


def llm_summarize(db, name, msgs):
    env = {}
    for line in open("./.env.local"):
        m = re.match(r"^([A-Z_]+)=(.*)$", line.strip())
        if m:
            env[m.group(1)] = m.group(2)
    # 1 Dec: provider-a 401 (dead key) — provider_chain picks a live endpoint (provider-b).
    import sys as _sys
    _sys.path.insert(0, "./scripts")
    # FIX: model from the DB setting, don't hardcode (deepseek-v4-flash is dead on provider-b)
    _model = setting(db, "llm_model", "deepseek-v4-flash") or "deepseek-v4-flash"
    chatter = "\n".join(f"[{m[1]} {m[2][:10]}] {m[0]}" for m in msgs[:25])
    system = (
        "You summarize NEW chatter about a crypto airdrop project the farmer is already working on. "
        "Ringkas yang RELEVAN buat farmer (Indonesian, 2-4 kalimat): quest baru? reward/bonus baru? "
        "deadline? perubahan syarat? scam alert? Abaikan basa-basi/repost lama. "
        "Kalau semua pesan tidak relevan, set 'relevan': false. "
        'Return STRICT JSON: {"relevan": true|false, "ringkasan": str, "action_hint": str} '
        "(action_hint = 1 langkah konkret yang disarankan, kosong kalau nggak ada)"
    )
    user = f"Project: {name}\nPESAN BARU:\n{chatter[:2400]}"
    # FIX: use call_llm_chain (retry + fallback + Connection: close)
    from provider_chain import call_llm_chain as _call
    _errs = []
    txt, _used = _call(setting(db, "llm_provider", "provider-b") or "provider-b", _model,
                       [{"role": "system", "content": system},
                        {"role": "user", "content": user}],
                       MAX_TOKENS, timeout=TIMEOUT_LLM, errors=_errs)
    if not txt:
        raise RuntimeError("all providers failed: " + "; ".join(f"{a}:{b}" for a, b in _errs[:4]))
    txt = txt or ""
    s, e = txt.find("{"), txt.rfind("}")
    if s == -1 or e <= s:
        return None
    try:
        return json.loads(txt[s:e + 1])
    except ValueError:
        return None  # P1-11b: truncated JSON from the LLM must not crash the job (rc!=0)


def main() -> int:
    db = sqlite3.connect(DB, timeout=15)
    db.execute("PRAGMA busy_timeout=5000")
    try:
        if setting(db, "llm_enabled") != "1":
            return 0
        if setting(db, "llm_func_updates", "0") != "1":
            return 0
        if int(setting(db, "llm_breaker_fails", "0") or 0) >= 10:
            return 0

        # P1-11: without ORDER BY, SQLite returns physical order — old projects may
        # never get a turn (and their watermark goes stale). Priority goes to recently changed.
        rows = db.execute("SELECT id, name FROM projects WHERE status='active' ORDER BY id DESC LIMIT 20").fetchall()
        if not rows:
            return 0
        print(f"[hat-updates] {len(rows)} projects being worked — processing max {MAX_PROJECTS}")
        for pid, pname in rows[:MAX_PROJECTS]:
            tokens = name_tokens(pname)
            if not tokens:
                continue
            conds = " OR ".join(["lower(text) LIKE ?"] * len(tokens))
            msgs = db.execute(f"SELECT text, chat, date FROM messages WHERE ({conds}) "
                              f"ORDER BY date DESC LIMIT 60",
                              tuple(f"%{t}%" for t in tokens)).fetchall()
            regexes = [re.compile(rf"\b{re.escape(t)}\b", re.I) for t in tokens]
            wm = setting(db, f"update_watermark:{pid}", "")
            fresh = [m for m in msgs if any(rx.search(m[0] or "") for rx in regexes)
                     and (not wm or m[2] > wm)]
            if not fresh:
                continue
            try:
                out = llm_summarize(db, pname, fresh)
            except Exception as e:
                bump_breaker(db)
                print(f"🚨 LLM failed for {pname}: {type(e).__name__}: {str(e)[:80]}")
                continue
            if not out or not out.get("relevan"):
                print(f"[hat-updates] {pname}: no relevant update ({len(fresh)} messages)")
            else:
                items_raw = setting(db, f"update:{pid}", "[]")
                try:
                    items = json.loads(items_raw or "[]")
                except ValueError:
                    items = []
                items.append({"at": datetime.now(timezone.utc).isoformat(),
                              "ringkasan": out.get("ringkasan", ""),
                              "hint": out.get("action_hint", ""),
                              "n_pesan": len(fresh),
                              "sample": [{"chat": m[1], "date": m[2], "text": (m[0] or "")[:200]} for m in fresh[:3]]})
                db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                           (f"update:{pid}", json.dumps(items[-10:])))
                hint = f"\n💡 {out.get('action_hint')}" if out.get("action_hint") else ""
                send_tg(db, f"🔄 <b>UPDATE — {pname}</b>\n{out.get('ringkasan', '')[:300]}{hint}")
                print(f"[hat-updates] {pname}: new update ({len(fresh)} messages)")
            # watermark = the newest message date (after LLM success OR nothing-relevant — both mean processed)
            latest = max(m[2] for m in fresh)
            db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                       (f"update_watermark:{pid}", latest))
            db.commit()
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    from hat_common import mark
    rc = main()
    mark("updates", rc == 0, f"rc={rc}")
    sys.exit(rc)
