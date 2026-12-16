#!/usr/bin/env python3
"""hat-research — F9a: deep-research kartu acc/batalkan (no-agent cron).

Bahan dari DB lokal (semua chat whitelisted, nameTokens) → LLM analist (chain
provider, 1 call/kartu) → laporan bermakna (ringkasan/quest terlewat/scam flags/
verdict) → simpan settings research:<id> + notif grup thread 9.
Pagar: flag llm_func_research, breaker shared, fail-open (LLM gagal = laporan
heuristik), verdict = LAPORAN (bukan keputusan).
"""
import json
import os
import re
import sqlite3
import sys
import time
import urllib.request
from datetime import datetime, timezone

DB = os.environ.get("HAT_DB", "./data/airdrop.db")
MAX_MESSAGES = 50
# F9b-FIX: 3000 token = model reasoning butuh 80-300s untuk mengisinya,
# melewati timeout. Laporan JSON (ringkasan+3 list+justifikasi) muat di 1200.
MAX_TOKENS = 1200
# F9b-FIX: 240s x 4 provider x 2 model x 2 attempt = 64 menit worst case,
# lebih lama dari interval cron 30m -> run menumpuk. 75s cukup untuk model
# reasoning (terukur 44-84s) dan worst case jadi ~20 menit.
TIMEOUT_LLM = 110
# F9b-FIX: pagar wall-clock. Satu kartu per run, tapi chain bisa 4 provider x
# 2 model x 2 attempt. Tanpa budget, kalau semua provider hidup-lambat satu
# run bisa lewat interval cron 30m dan run berikut menumpuk.
BUDGET_SEC = 1200  # 20 menit, di bawah cron 30m
_T_START = time.time()  # direset di main(); dibaca llm_analyze untuk budget

GENERIC = set("""airdrop blockchain chain network protocol foundation finance official testnet mainnet
quest labs lab dao the and app new token coin crypto quantum exchange model action gtd wl fcfs nft
mint season drop free claim reward rewards points task tasks waitlist whitelist presale tge og alpha
spot allocation snapshot listing launch live farm farming eligible eligibility galxe zealy layer3
campaign beta giveaway hold phase price round sale stake staking""".split())


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def setting(db, key, default=""):
    row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row[0] if row else default


def bump_breaker(db):
    n = int(setting(db, "llm_breaker_fails", "0") or 0) + 1
    db.execute("INSERT INTO settings(key,value) VALUES('llm_breaker_fails',?) "
               "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(n),))
    db.commit()
    if n >= 10:
        send_tg(db, f"🚨 LLM BREAKER TRIP ({n} fails) — hat-research berhenti. Reset manual.")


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
    for paren in re.findall(r"\(([^()]+)\)", name):
        for w in re.findall(r"[a-z0-9]{2,}", paren.lower()):
            if w not in GENERIC:
                out.add(w)
    return sorted(out)[:3]


def gather(db, tokens, limit=MAX_MESSAGES):
    if not tokens:
        return [], []
    conds = " OR ".join(["lower(text) LIKE ?"] * len(tokens))
    rows = db.execute(f"SELECT text, chat, date, reactions, replies, msg_id FROM messages "
                      f"WHERE {conds} ORDER BY date DESC LIMIT {limit * 3}",
                      tuple(f"%{t}%" for t in tokens)).fetchall()
    regexes = [re.compile(rf"\b{re.escape(t)}\b", re.I) for t in tokens]
    msgs, links = [], []
    seen_links = set()
    for text, chat, date, reacts, replies, msg_id in rows:
        t = text or ""
        if not any(rx.search(t) for rx in regexes):
            continue
        msgs.append({"chat": chat, "date": date, "reacts": reacts or 0, "replies": replies or 0,
                     "text": t[:300], "link": f"https://t.me/{chat}/{msg_id}"})
        for u in re.findall(r"https?://\S+", t):
            u = u.rstrip(".,;:!?)]}")
            from urllib.parse import urlparse
            try:
                host = (urlparse(u).hostname or "").lower()
            except Exception:
                continue
            root = host.split(".")[-2:-1][0] if "." in host else host
            if root in {"x", "twitter", "t", "telegram", "discord", "github", "medium", "mirror",
                        "youtu", "youtube", "opensea", "galxe", "zealy", "layer3", "questn",
                        "linktr", "notion", "gitbook", "reddit", "instagram"}:
                continue
            if re.search(r"(^|[.\-])(bridge|faucet|explorer|scan|rpc|docs?)([.\-]|$)", host):
                continue
            if u not in seen_links:
                seen_links.add(u)
                links.append(u)
    return msgs[:limit], links[:15]


def heuristics(msgs, links):
    if not msgs:
        return {"mentions": 0, "chats": 0, "hype": 0, "age_days": 0}
    chats = {m["chat"] for m in msgs}
    hype = sum(m["reacts"] for m in msgs) + sum(m["replies"] for m in msgs) * 3
    dates = sorted(m["date"] for m in msgs if m.get("date"))
    age = 0
    if dates:
        try:
            d0 = datetime.fromisoformat(dates[0].replace("Z", "+00:00"))
            age = (datetime.now(timezone.utc) - d0).days
        except Exception:
            pass
    return {"mentions": len(msgs), "chats": len(chats), "hype": hype, "age_days": age}


def llm_analyze(db, name, body, msgs, links, heur, prior=None, is_delta=False):
    env = {}
    for line in open("./.env.local"):
        m = re.match(r"^([A-Z_]+)=(.*)$", line.strip())
        if m:
            env[m.group(1)] = m.group(2)
    # 1 Des: provider-a 401 (key mati) — provider_chain memilih endpoint hidup (provider-b).
    import sys as _sys
    _sys.path.insert(0, "./scripts")
    _pref = setting(db, "llm_provider", "provider-b") or "provider-b"
    # F9b-FIX: model dari setting DB, jangan hardcode — dulu "deepseek-v4-flash"
    # dipaku di request sehingga ganti model di UI Setelan tidak berefek sama sekali.
    _model = setting(db, "llm_model", "deepseek-v4-flash") or "deepseek-v4-flash"
    chatter = "\n".join(f"[{m['chat']} {m['date'][:10]}] {m['text']}" for m in msgs[:30])

    if is_delta and prior:
        # delta mode: fokus di pesan baru + konteks laporan lama
        system = (
            "You re-analyze a crypto airdrop project after NEW chatter arrived. You have the previous "
            "report and only the NEW messages. Report what CHANGED: new quests? scam status changed? "
            "faucet/launch updates? verdict change? Keep the same report structure. "
            "verdict: 'layak' | 'ragu' | 'hindari'. Field 'perubahan' = ringkasan delta (Indonesian, "
            "2-3 kalimat; kosong kalau tak ada perubahan berarti). "
            'Return STRICT JSON: {"ringkasan": str, "quest_terlewat": [str], "link_quest": [str], '
            '"scam_flags": [str], "verdict": "layak"|"ragu"|"hindari", "justifikasi": str, '
            '"perubahan": str}'
        )
        prior_summary = json.dumps({k: prior.get(k) for k in ("verdict", "quest_terlewat", "scam_flags", "justifikasi")}, ensure_ascii=False)
        user = (f"Project: {name}\nLAPORAN SEBELUMNYA: {prior_summary[:800]}\n"
                f"Statistik: {json.dumps(heur)}\nLinks: {json.dumps(links[:10])}\n"
                f"PESAN BARU (fokus di sini):\n{chatter[:2200]}")
    else:
        system = (
            "You analyze a crypto airdrop project based on finder-group chatter. Produce an analyst report: "
            "1) ringkasan kampanye (apa project ini, 2-3 kalimat, Indonesian), "
            "2) quest terlewat: tasks/quests mentioned in chatter that the card might have missed (list, Indonesian), "
            "3) link quest asli dari chatter (URLs), "
            "4) scam_flags: pola mencurigakan dengan ALASAN (list, Indonesian; empty if clean), "
            "5) verdict: 'layak' (real opportunity worth template) | 'ragu' (uncertain, need operator review) | "
            "'hindari' (scam/spam indicators). JUSTIFY your verdict. "
            'Return STRICT JSON: {"ringkasan": str, "quest_terlewat": [str], "link_quest": [str], '
            '"scam_flags": [str], "verdict": "layak"|"ragu"|"hindari", "justifikasi": str}'
        )
        user = (f"Project: {name}\nKartu body: {(body or '')[:800]}\n"
                f"Statistik: {json.dumps(heur)}\nLinks non-infra: {json.dumps(links[:10])}\n"
                f"Chatter:\n{chatter[:2400]}")
    # F9b-FIX: pakai call_llm_chain (retry + fallback provider + Connection: close).
    # urlopen mentah ke satu provider = satu timeout mematikan seluruh riset.
    from provider_chain import call_llm_chain as _call
    _errs = []
    _t_left = BUDGET_SEC - (time.time() - _T_START)
    if _t_left < 60:
        raise RuntimeError(f"budget run habis ({_t_left:.0f}s sisa) — kartu dibiarkan di antrean")
    # bagi sisa waktu ke rantai (maks 4 provider x 2 attempt)
    _t_call = max(30, min(TIMEOUT_LLM, int(_t_left // 8)))
    txt, _used = _call(_pref, _model,
                       [{"role": "system", "content": system},
                        {"role": "user", "content": user}],
                       MAX_TOKENS, timeout=_t_call, errors=_errs)
    if not txt:
        raise RuntimeError("semua provider gagal: " + "; ".join(f"{a}:{b}" for a, b in _errs[:4]))
    txt = txt or ""
    s, e = txt.find("{"), txt.rfind("}")
    return json.loads(txt[s:e + 1]) if s != -1 else None


def main() -> int:
    db = sqlite3.connect(DB, timeout=15)
    db.execute("PRAGMA busy_timeout=5000")
    try:
        if setting(db, "llm_enabled") != "1":
            return 0
        if setting(db, "llm_func_research", "0") != "1":
            return 0
        if int(setting(db, "llm_breaker_fails", "0") or 0) >= 10:
            return 0

        global _T_START
        _T_START = time.time()
        queue = setting(db, "research_queue", "")
        queue_ids = [int(x) for x in queue.split(",") if x.strip().isdigit()]
        if not queue_ids:
            return 0

        cid = queue_ids[0]
        row = db.execute("SELECT name, body, links_json, status FROM opportunities WHERE id=?", (cid,)).fetchone()
        if not row:
            # kartu hilang — buang dari antrean
            rest = queue_ids[1:]
            db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('research_queue',?)", (",".join(map(str, rest)),))
            db.commit()
            return 0
        name, body, links_json, status = row

        tokens = name_tokens(name)
        msgs, links = gather(db, tokens)
        heur = heuristics(msgs, links)
        card_links = json.loads(links_json or "[]")
        all_links = list(dict.fromkeys((card_links or []) + links))[:15]

        # F9 v1.2 — watermark + delta: pisahkan pesan baru vs lama
        prior_raw = setting(db, f"research:{cid}", "")
        # P1-13: json.loads di luar try = satu baris rusak mematikan seluruh run
        try:
            prior = json.loads(prior_raw) if prior_raw else None
        except ValueError:
            prior = None
        watermark = setting(db, f"research_watermark:{cid}", "")
        is_delta = bool(prior and watermark and prior.get("llm"))
        if is_delta and msgs:
            new_msgs = [m for m in msgs if (m.get("date") or "") > watermark]
            if not new_msgs:
                # nol pesan baru = SKIP riset (hemat LLM) — laporan lama tetap berlaku
                print(f"[hat-research] {name}: skip — nol update sejak riset terakhir ({watermark[:16]})")
                # P1-14: dulu kirim TG tiap 30 menit per kartu = spam. Simpan jejak,
                # notif maks 1x/24 jam per kartu.
                last_note = setting(db, f"research_nonews_notified:{cid}", "")
                if (not last_note) or (now_iso()[:10] != str(last_note)[:10]):
                    if os.environ.get("HAT_SKIP_NOTIFY") != "1":
                        send_tg(db, f"🔄 <b>{name}</b> — nol update sejak riset terakhir ({watermark[:16]}). "
                                    f"Laporan lama ({prior.get('llm', {}).get('verdict', '?')}) tetap berlaku.")
                    db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                               (f"research_nonews_notified:{cid}", now_iso()))
                    db.commit()
                return 0
            msgs = new_msgs  # fokus analisa di pesan baru doang
            heur_new = heuristics(msgs, links)
            heur = {**heur, "pesan_baru": len(new_msgs)}

        try:
            report = llm_analyze(db, name, body, msgs, all_links, heur,
                                 prior=(prior or {}).get("llm") if is_delta else None,
                                 is_delta=is_delta)
        except Exception as e:
            bump_breaker(db)
            report = None
            print(f"🚨 hat-research: LLM gagal {name} — {type(e).__name__}: {str(e)[:80]}")

        # F9b-FIX: LLM gagal JANGAN timpa laporan lama & JANGAN maju watermark.
        # Dulu: base tanpa "llm" menimpa research:<id> (justifikasi/scam_flags/
        # quest_terlewat hilang) DAN watermark maju -> pesan itu tak pernah dibaca
        # LLM selamanya. Sekarang: pertahankan laporan lama, re-queue kartu,
        # watermark tetap, breaker dihitung.
        if report is None and prior:
            keep = dict(prior)
            keep["at"] = now_iso()
            keep["status_kartu"] = status
            keep["llm_gagal_at"] = now_iso()
            keep["llm_gagal_n"] = int(keep.get("llm_gagal_n") or 0) + 1
            db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                       (f"research:{cid}", json.dumps(keep)))
            # kartu tetap di antrean (belum di-riset) -> dicoba lagi run berikutnya
            db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('research_queue',?)",
                       (",".join(map(str, queue_ids)),))
            hist_raw0 = setting(db, f"research_history:{cid}", "[]")
            try:
                hist0 = json.loads(hist_raw0 or "[]")
            except ValueError:
                hist0 = []
            hist0.append({"at": now_iso(), "verdict": "gagal",
                          "perubahan": "LLM gagal — laporan lama dipertahankan, kartu tetap di antrean"})
            db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                       (f"research_history:{cid}", json.dumps(hist0[-5:])))
            db.commit()
            print(f"[hat-research] {name}: LLM gagal — laporan lama dipertahankan, kartu tetap di antrean")
            if os.environ.get("HAT_SKIP_NOTIFY") != "1":
                send_tg(db, f"⚠️ <b>ANALISA — {name}</b>\nLLM gagal (breaker {int(setting(db, 'llm_breaker_fails', '0') or 0)}/10). "
                            f"Laporan lama dipertahankan: verdict <b>{(prior.get('llm') or {}).get('verdict', '?')}</b>. "
                            f"Kartu tetap di antrean.")
            return 0

        base = {"at": now_iso(), "name": name, "status_kartu": status, **heur,
                "links": all_links, "sample": msgs[:5]}
        if report:
            base["llm"] = report
        db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                   (f"research:{cid}", json.dumps(base)))
        # v1.2: watermark = tanggal pesan terbaru saat ini + history append (maks 5)
        # (hanya kalau LLM benar-benar membaca pesan ini)
        if msgs:
            latest_date = max((m.get("date") or "") for m in msgs)
            db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                       (f"research_watermark:{cid}", latest_date))
        hist_raw = setting(db, f"research_history:{cid}", "[]")
        try:
            hist = json.loads(hist_raw or "[]")
        except ValueError:
            hist = []
        hist.append({"at": now_iso(), "verdict": (report or {}).get("verdict", "fallback"),
                     "perubahan": (report or {}).get("perubahan", "") if report else "LLM gagal — heuristik saja"})
        db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                   (f"research_history:{cid}", json.dumps(hist[-5:])))
        # geser antrean
        rest = queue_ids[1:]
        db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('research_queue',?)",
                   (",".join(map(str, rest)),))
        db.commit()

        if report:
            verdict = report.get("verdict", "ragu")
            icon = {"layak": "✅", "ragu": "⚠️", "hindari": "🚨"}.get(verdict, "⚠️")
            flags = report.get("scam_flags") or []
            send_tg(db, (f"🔬 <b>ANALISA — {name}</b>\n"
                         f"{icon} Verdict: <b>{verdict}</b>\n"
                         f"📊 {heur['mentions']} pesan · {heur['chats']} chat · hype {heur['hype']} · usia {heur['age_days']}h\n"
                         f"📝 {(report.get('ringkasan') or '')[:250]}\n"
                         + (f"🔗 Quest terlewat: {'; '.join(report.get('quest_terlewat', [])[:3])}\n" if report.get("quest_terlewat") else "")
                         + (f"⚠️ Scam flags: {'; '.join(flags[:2])}\n" if flags else "")
                         + f"<i>{(report.get('justifikasi') or '')[:200]}</i>"))
            print(f"[hat-research] {name}: {verdict} ({heur['mentions']} pesan/{heur['chats']} chat)")
        else:
            send_tg(db, f"🔬 <b>ANALISA — {name}</b>\n(fallback heuristik — LLM gagal)\n"
                        f"📊 {heur['mentions']} pesan · {heur['chats']} chat · hype {heur['hype']}\n"
                        f"🔗 Links: {len(all_links)}")
            print(f"[hat-research] {name}: fallback heuristik")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    from hat_common import mark
    rc = main()
    mark("research", rc == 0, f"rc={rc}")
    sys.exit(rc)