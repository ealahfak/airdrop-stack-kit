#!/usr/bin/env python3
"""hat-missions — F6a: LLM mission generation for work projects (no-agent cron).

Take at most 2 active projects never generated before → collect chatter
from the messages table (name tokens, word-boundary) → LLM provider-a designs at most 8
missions (anti-hallucination guard: the link must appear in chatter/enrichment, t.me
rejected) → INSERT tasks kind='manual' + notes '[llm]' → notify NEW MISSIONS to
group thread 9. Breaker + flags are shared with hat-enrich.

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
from datetime import datetime, timedelta, timezone

DB = os.environ.get("HAT_DB", "./data/airdrop.db")
MAX_PROJECTS = 2
MAX_MISSIONS = 8
MIN_CHATTER = 3
TIMEOUT_LLM = 240

# generic tokens — same pattern as the screener's GENERIC_WORDS (never use as name tokens)
GENERIC = set("""airdrop blockchain chain network protocol foundation finance official testnet mainnet
quest labs lab dao the and app new token coin crypto quantum exchange model action gtd wl fcfs nft
mint season drop free claim reward rewards points task tasks waitlist whitelist presale tge og alpha
spot allocation snapshot listing launch live farm farming eligible eligibility galxe zealy layer3
campaign beta giveaway hold phase price round sale stake staking the for with this that from""".split())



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


def setting(db, key, default=""):
    row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row[0] if row else default


def bump_breaker(db, alarm=False):
    n = int(setting(db, "llm_breaker_fails", "0") or 0) + 1
    db.execute("INSERT INTO settings(key,value) VALUES('llm_breaker_fails',?) "
               "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(n),))
    db.commit()
    if n >= 10:
        send_tg(db, f"🚨 LLM BREAKER TRIP ({n} fails) — hat-missions stopped. Reset manually in Settings.")


def reset_breaker(db):
    if setting(db, "llm_breaker_fails"):
        db.execute("UPDATE settings SET value='0' WHERE key='llm_breaker_fails'")
        db.commit()


def name_tokens(name: str):
    out = set()
    for w in re.findall(r"[a-z0-9]{3,}", name.lower()):
        if w not in GENERIC:
            out.add(w)
    for paren in re.findall(r"\(([^()]+)\)", name):
        for w in re.findall(r"[a-z0-9]{2,}", paren.lower()):
            if w not in GENERIC:
                out.add(w)
    return sorted(out)[:3]


def chatter_for(db, tokens: list, limit=20):
    if not tokens:
        return []
    conds = " OR ".join(["lower(text) LIKE ?"] * len(tokens))
    rows = db.execute(f"SELECT text, chat, date FROM messages WHERE {conds} ORDER BY date DESC LIMIT 200",
                      tuple(f"%{t}%" for t in tokens)).fetchall()
    regexes = [re.compile(rf"\b{re.escape(t)}\b", re.I) for t in tokens]
    out = []
    for text, chat, date in rows:
        t = (text or "")[:400]
        if any(re.search(rx, t) for rx in regexes):
            out.append(f"{t} [src: t.me/{chat}/{date}]")
    return out[:limit]


def llm_call(prompt_system: str, prompt_user: str) -> dict | None:
    provider = flag_db("llm_provider", "provider-a")
    model = flag_db("llm_model") or "deepseek-v4-flash"
    txt, used = call_llm_chain(provider, model,
                               [{"role": "system", "content": prompt_system},
                                {"role": "user", "content": prompt_user}],
                               max_tokens=6000, timeout=TIMEOUT_LLM)
    if not txt:
        return None
    s_, e_ = txt.find("{"), txt.rfind("}")
    if s_ == -1 or e_ <= s_:
        return None
    return json.loads(txt[s_:e_ + 1])


def send_tg(db, text: str):
    try:
        env = {}
        for line in open("./.env.local"):
            m = re.match(r"^([A-Z_]+)=(.*)$", line.strip())
            if m:
                env[m.group(1)] = m.group(2)
        payload = {"chat_id": env["TELEGRAM_CHAT_ID"], "text": text[:4000]}
        if env.get("TELEGRAM_THREAD_ID"):
            payload["message_thread_id"] = int(env["TELEGRAM_THREAD_ID"])
        req = urllib.request.Request(f"https://api.telegram.org/bot{env['TELEGRAM_BOT_TOKEN']}/sendMessage",
                                     data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=15)
    except Exception:
        pass  # notification failure must not kill the pipeline (fail-open)


SKIP_TTL_HARI = 7


def generate_for(db, pid: int, name: str, enrichment: str) -> int:
    tokens = name_tokens(name)
    chat = chatter_for(db, tokens)
    if len(chat) < MIN_CHATTER:
        # A skip MUST be dated. Without `at`, the "never generated" query used to
        # treat it as finished → the project stayed locked even when chatter later
        # grew. Now a skip expires after SKIP_TTL_HARI.
        db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                   (f"missions_done:{pid}",
                    json.dumps({"skipped": "chatter kurang", "n": len(chat), "at": now_iso()})))
        db.commit()
        return -1  # honest skip, can be retried later

    system = (
        "You design a farming mission checklist for a crypto airdrop project (Galxe-style). "
        "Use the project info and finder-group chatter. Missions must be concrete, actionable tasks "
        "(e.g. 'Mint badge Wave 3', 'Swap minimal $10 di testnet', 'Deploy smart contract di testnet'). "
        "If the chatter describes a WEEKLY campaign series (Week 1, Week 2, Season S4), create ONE task "
        "per week with the week number, freq 'weekly'. Form-filling tasks count as missions too. "
        "Daily recurring stuff (check-in, daily quest) is added automatically — do not duplicate those. "
        "Each chatter line ends with 'src:' + the t.me permalink of that message. "
        "For each mission: 'link' = the EXACT URL where the task is done (quest/form/app page) copied "
        "from info/chatter — NEVER a t.me/telegram message link, never invent one, use '' if absent. "
        "'source' = the t.me permalink from the src: of the chatter line this mission comes from. "
        f"Return STRICT JSON: {{missions: [{{title: string (Indonesian, max 60 chars, specific), "
        f"freq: 'once'|'daily'|'weekly', onchain: boolean, chain: string ('' or e.g. 'base-sepolia'), "
        f"link: string (exact task URL or ''), source: string}}]}} — max {MAX_MISSIONS} missions. "
        "If nothing concrete is known, return an empty list."
    )
    user = f"Project: {name}\nInfo: {enrichment[:500] or '{}'}\nFinder chatter:\n" + "\n".join(chat)[:2200]

    try:
        v = llm_call(system, user)
    except Exception as e:
        bump_breaker(db)
        print(f"🚨 hat-missions: LLM failed for {name} — {type(e).__name__}: {str(e)[:80]}")
        return -2

    missions = (v or {}).get("missions") or []
    chat_all = " ".join(chat) + (enrichment or "")
    added = []
    for m in missions[:MAX_MISSIONS]:
        title = (m.get("title") or "").strip()[:80]
        if not title:
            continue
        freq = m.get("freq") if m.get("freq") in ("once", "daily", "weekly") else "once"
        link = (m.get("link") or "").strip()
        if not link.startswith("http") or "t.me" in link or link not in chat_all:
            link = ""  # guard: invented links are dropped
        source = (m.get("source") or "").strip()[:200]
        db.execute("INSERT INTO tasks(project_id, title, freq, link, chain, created_at, kind) "
                   "VALUES(?,?,?,?,?,?, 'manual')",
                   (pid, f"{title}", freq, link, (m.get("chain") or "")[:20], now_iso()))
        added.append(f"• {title}" + (f" — {link}" if link else ""))

    db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
               (f"missions_done:{pid}", json.dumps({"n": len(added), "at": now_iso()})))
    db.commit()
    if added:
        send_tg(db, f"🆕 <b>NEW MISSIONS — {name}</b>\n" + "\n".join(added[:8]))
    return len(added)


def main() -> int:
    db = sqlite3.connect(DB, timeout=15)
    db.execute("PRAGMA busy_timeout=5000")
    try:
        if setting(db, "llm_enabled") != "1":
            return 0
        if setting(db, "llm_func_missions", "0") != "1":
            return 0
        if int(setting(db, "llm_breaker_fails", "0") or 0) >= 10:
            return 0

        # active projects never generated (missions_done:<pid> has no entry)
        # Locked = already succeeded, OR a skip still inside its validity window.
        # The comparison uses real datetimes, NOT LIKE on the ISO string —
        # LIKE '%2026-11-23%' also matches 2026-11-23..2026-11-30 whatever the
        # time, so a 1-day skip leaked through (bug caught by the test).
        cutoff = datetime.now(timezone.utc) - timedelta(days=SKIP_TTL_HARI)
        locked = set()
        for k, v in db.execute(
            "SELECT key, value FROM settings WHERE key LIKE 'missions_done:%'"
        ).fetchall():
            try:
                pid_l = int(k.replace("missions_done:", ""))
            except ValueError:
                continue
            try:
                info = json.loads(v or "{}")
            except Exception:
                info = {}
            if info.get("skipped") != "chatter kurang":
                locked.add(pid_l)          # success / a real zero-entry run -> lock
                continue
            at = info.get("at")
            try:
                at_dt = datetime.fromisoformat(str(at).replace("Z", "+00:00"))
            except Exception:
                continue                    # old skip without `at` -> let it go
            if at_dt.tzinfo is None:
                at_dt = at_dt.replace(tzinfo=timezone.utc)
            if at_dt > cutoff:
                locked.add(pid_l)          # the skip is still in effect

        rows = [
            r for r in db.execute(
                "SELECT id, name, COALESCE(enrichment,'') FROM projects "
                "WHERE status='active' ORDER BY id"
            ).fetchall()
            if r[0] not in locked
        ][:MAX_PROJECTS]
        if not rows:
            return 0

        tripped = False
        for pid, name, enrichment in rows:
            n = generate_for(db, pid, name, enrichment)
            if n == -2:
                tripped = True
                break  # breaker tripped — stop this run
            print(f"[hat-missions] {name}: {n} missions" if n >= 0 else f"[hat-missions] {name}: skip (not enough chatter)")

        # P1-10: reset_breaker() used to be called unconditionally → the streak was
        # always 0 and the 10x breaker never tripped. Reset only when the run didn't trip.
        if not tripped:
            reset_breaker(db)
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    from hat_common import mark
    rc = main()
    mark("missions", rc == 0, f"rc={rc}")
    sys.exit(rc)
