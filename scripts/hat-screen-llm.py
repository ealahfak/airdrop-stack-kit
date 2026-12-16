#!/usr/bin/env python3
"""hat-screen-llm.py — LLM rescue layer for messages the V2 screener dropped.

stdin : JSON {"items":[{"chat","msg_id","text"}]}  (sent by the /api/cron/poll route)
stdout: JSON {"calls":N,"rescued":N,"results":[{"chat","msg_id","opportunity","tier",
        "name","link","quest_type","reason"}]}

Why it exists: V1 used a 2x LLM vote (news.ts llmEvaluateOpportunity) and that is what made it
"rarely skip". V2 is pure heuristics. This script ONLY judges messages that already failed the
gate — it does not replace the gate, so the cost stays small.

Guard: llm_enabled=1, llm_func_screen=1, cap llm_screen_daily_max (default 200 calls/day),
counter llm_screen_usage_<date>. Fail/timeout = zero rescues (the poll pipeline must not die).
"""
import json
import os
import sqlite3
import sys
import time
import datetime as dt

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "..", "data", "airdrop.db")
sys.path.insert(0, HERE)

PROMPT = """Kamu penyaring peluang airdrop untuk operator yang benar-benar menggarap kampanye (testnet, quest, waitlist, poin, mint gratis).

Pesan berikut SUDAH GUGUR filter heuristik otomatis. Tugasmu: putuskan apakah pesan ini tetap memuat PELUANG YANG BISA DIGARAP, bukan berita/obrolan/iklan.

Aturan:
- opportunity=true hanya kalau ada aksi konkret: daftar/klaim/kerjakan task, testnet live, waitlist/whitelist buka, quest platform, mint gratis, program poin.
- Pesan digest/recap (berisi banyak proyek sekaligus) = opportunity=true HANYA kalau satu proyek dominan dan punya aksi jelas; kalau ragu -> false dengan reason "digest".
- Iklan, giveaway tanpa aksi, harga/chart, ucapan terima kasih, spekulasi -> false.
- tier: S = funded jelas + tokenomics airdrop + early/low effort; A = mayoritas sinyal bagus; B = belum terbukti; C = effort tinggi/nilai rendah.
- name: nama PROYEK (maks 40 char), bukan kata ganti/kata umum/ambil dari nama file. Kalau tak yakin -> string kosong dan opportunity=false.
- link: hanya URL yang benar-benar muncul di teks atau daftar URL tersembunyi yang diberikan. Kalau tidak ada, string kosong.
- Jangan mengarang funding/tokenomics/follower. Ragu -> biarkan.

Balas HANYA JSON satu baris:
{"opportunity":true|false,"tier":"S|A|B|C","name":"...","link":"...","quest_type":"testnet|quest|waitlist|nft|social|other","reason":"maks 12 kata"}"""


def ensure_judged(c):
    c.execute("""CREATE TABLE IF NOT EXISTS screen_llm_judged (
        chat TEXT NOT NULL, msg_id INTEGER NOT NULL, opportunity INTEGER NOT NULL,
        at TEXT NOT NULL, PRIMARY KEY (chat, msg_id))""")
    c.commit()


def already_judged(c, items):
    if not items:
        return set()
    q = ",".join("(?,?)" for _ in items)
    args = [x for it in items for x in (str(it.get("chat")), int(it.get("msg_id") or 0))]
    rows = c.execute(f"SELECT chat, msg_id FROM screen_llm_judged WHERE (chat,msg_id) IN ({q})", args).fetchall()
    return {(r[0], int(r[1])) for r in rows}


def mark_judged(c, out):
    c.execute("INSERT OR REPLACE INTO screen_llm_judged (chat,msg_id,opportunity,at) VALUES (?,?,?,?)",
              (str(out.get("chat")), int(out.get("msg_id") or 0), 1 if out.get("opportunity") else 0,
               dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")))


def get_setting(c, key, default=None):
    row = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row[0] if row else default


def put_setting(c, key, value):
    c.execute(
        "INSERT INTO settings (key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, str(value)),
    )


def parse_json(txt):
    s = (txt or "").strip()
    if "```" in s:
        s = s.split("```")[1] if len(s.split("```")) > 1 else s
        s = s.removeprefix("json").strip()
    i, j = s.find("{"), s.rfind("}")
    if i < 0 or j <= i:
        return None
    try:
        return json.loads(s[i:j + 1])
    except Exception:
        return None


def main():
    try:
        payload = json.load(sys.stdin)
    except Exception:
        print(json.dumps({"error": "stdin is not JSON"}))
        return 0
    items = (payload.get("items") or [])[:25]  # upper bound from the route; trimmed again below
    if not items:
        print(json.dumps({"calls": 0, "rescued": 0, "results": []}))
        return 0

    c = sqlite3.connect(DB, timeout=10)
    try:
        if get_setting(c, "llm_enabled", "0") != "1" or get_setting(c, "llm_func_screen", "0") != "1":
            print(json.dumps({"skipped": "llm_func_screen off", "calls": 0, "rescued": 0, "results": []}))
            return 0
        provider = get_setting(c, "llm_provider", "provider-b")
        model = get_setting(c, "llm_model", "deepseek-v4-flash")
        cap = int(get_setting(c, "llm_screen_daily_max", "200") or 200)
        # The route gives 150 s for the whole child process. One provider-b call
        # measures ~20 s (can be far slower when cold), so the queue MUST be
        # trimmed + stopped by its own deadline, not killed by SIGKILL.
        batch = int(get_setting(c, "llm_screen_batch", "6") or 6)
        deadline = float(get_setting(c, "llm_screen_deadline", "110") or 110)
        ensure_judged(c)
        seen = already_judged(c, items)
        items = [it for it in items if (str(it.get("chat")), int(it.get("msg_id") or 0)) not in seen]
        items = items[:max(1, batch)]
        if not items:
            print(json.dumps({"skipped": "all candidates already judged", "calls": 0, "rescued": 0, "results": []}))
            return 0
        day = dt.date.today().isoformat()
        key = f"llm_screen_usage_{day}"
        usage = json.loads(get_setting(c, key, "{}") or "{}")
        used = int(usage.get("calls", 0))
        if used >= cap:
            print(json.dumps({"skipped": f"daily cap {cap} reached", "calls": 0, "rescued": 0, "results": []}))
            return 0

        from provider_chain import call_llm_chain
    finally:
        c.close()

    results, calls, rescued = [], 0, 0
    t0 = time.monotonic()
    for it in items:
        if used >= cap:
            break
        left = deadline - (time.monotonic() - t0)
        if left < 15:
            results.append({"chat": it.get("chat"), "msg_id": it.get("msg_id"), "opportunity": False,
                            "tier": "B", "name": "", "link": "", "quest_type": "other",
                            "reason": "tenggat_habis"})
            continue
        text = str(it.get("text") or "")[:1500]
        urls = [u for u in (it.get("urls") or []) if isinstance(u, str) and u.startswith("http")]
        user = f"Pesan:\n{text}"
        if urls:
            user += "\n\nURL tersembunyi (buat tautan):\n" + "\n".join(urls[:5])
        txt, _prov = call_llm_chain(provider, model, [
            {"role": "system", "content": PROMPT},
            {"role": "user", "content": user},
        ], 400, timeout=int(min(45, max(15, left))))
        calls += 1
        used += 1
        v = parse_json(txt) if txt else None
        out = {"chat": it.get("chat"), "msg_id": it.get("msg_id"), "opportunity": False,
               "tier": "B", "name": "", "link": "", "quest_type": "other", "reason": "llm_gagal" if not v else ""}
        if v:
            name = str(v.get("name") or "").strip()[:40]
            link = str(v.get("link") or "").strip()
            # invented links are rejected — only what appears in the text/hidden URLs
            if link and link not in text and link not in urls:
                link = ""
            out.update({
                "opportunity": bool(v.get("opportunity")),
                "tier": str(v.get("tier") or "B").upper()[:1] if str(v.get("tier") or "B").upper()[:1] in "SABC" else "B",
                "name": name,
                "link": link,
                "quest_type": str(v.get("quest_type") or "other")[:20],
                "reason": str(v.get("reason") or "")[:80],
            })
            if out["opportunity"] and out["name"]:
                rescued += 1
        results.append(out)

    c = sqlite3.connect(DB, timeout=10)
    try:
        ensure_judged(c)
        for r in results:
            if r.get("reason") != "tenggat_habis":
                mark_judged(c, r)
        put_setting(c, key, json.dumps({"calls": used, "rescued": int(usage.get("rescued", 0)) + rescued}))
        c.commit()
    finally:
        c.close()
    print(json.dumps({"calls": calls, "rescued": rescued, "results": results}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
