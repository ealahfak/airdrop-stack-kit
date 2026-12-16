#!/usr/bin/env python3
"""hat-probe — F7a: probe otomatis kartu kandidat (no-agent cron).

Ambil maks 2 kartu S/A new yang belum diprobe + link non-infra →
aa quest probe (read-only: goto + snapshot) → simpan hasil ke settings
template_probe:<id> → klasifikasi kasar (form-only/wallet/dead/blocked/ambiguous) →
notif grup thread 9. Eskalasi ke Hermes agent-mode setelah 2x ambigu.
Pagar: flag llm_func_probe, maks 2/run, dead = sekali, skip kalau exec_lock aktif.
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
# Default 2/run supaya cron 2 jam tidak pernah menabrak hat-exec. Override
# HAT_PROBE_MAX untuk reprobe massal setelah classifier diperbaiki.
MAX_CARDS = int(os.environ.get("HAT_PROBE_MAX", "2"))
# Kartu yang WAJIB diprobe ulang walau sudah punya template_probe — dipakai
# setelah classifier diperbaiki, supaya verdict lama yang salah tidak menetap.
# Contoh: HAT_PROBE_FORCE=90,42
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


# Tag yang benar-benar bisa diisi user. `fields` dari snapshot aa memuat SEMUA
# elemen interaktif termasuk <a> — 25 anchor navigasi pernah dihitung sebagai
# form field, jadi halaman 404 diklasifikasi "form-only" (kasus make.fun #42).
INPUT_TAGS = {"input", "textarea", "select"}

# Form yang isinya cuma SATU kotak email = newsletter/langganan, bukan cara ikut
# program. Dulu halaman seperti ini dicap "form-only" dan lolos ke antrean ACC.
EMAIL_HINTS = ("email", "e-mail", "surel", "mail")
NEWSLETTER_HINTS = ("newsletter", "subscribe", "berlangganan", "langganan", "updates",
                    "stay in the loop", "notify me", "kabari", "buletin")


def _is_newsletter(probe: dict) -> bool:
    """True kalau satu-satunya field isian adalah email untuk langganan."""
    fields = _real_fields(probe)
    if len(fields) != 1:
        return False
    f = fields[0]
    blob = " ".join(str(f.get(k) or "") for k in ("type", "label", "name", "placeholder", "id")).lower()
    if not any(h in blob for h in EMAIL_HINTS):
        return False
    page = ((probe.get("title") or "") + " " + (probe.get("text") or "")[:600]).lower()
    return any(h in page for h in NEWSLETTER_HINTS)


# Halaman yang menyebut wallet tapi TIDAK punya tombol connect = halaman produk
# wallet (deskripsi fitur), bukan gate koneksi. Kasus nyata: tracsystems.io/tap-wallet
# ("TAP Wallet - Bitcoin DeFi") dicap wallet-page padahal tidak ada yang bisa diklik.
CONNECT_HINTS = ("connect wallet", "connect your wallet", "hubungkan wallet", "connect a wallet",
                 "link wallet", "tautkan wallet", "connect-wallet", "wallet connect")


def _has_connect(probe: dict) -> bool:
    """Ajakan connect wallet yang NYATA.

    Sumber pertama = elemen interaktif (tombol "Connect wallet"). Teks halaman
    hanya dipakai kalau tidak ada elemen sama sekali: halaman panjang seperti
    portal GenLayer memuat anchor "Connect wallet" di navbar (25 anchor) sehingga
    elemennya bukan tombol, sementara halaman produk TAP Wallet menulis
    "connect your wallet" di paragraf marketing tanpa tombol apa pun. Membaca
    teks lebih dulu membuat keduanya salah cap. Elemen dulu, teks sebagai cadangan.
    """
    fields = [f for f in (probe.get("fields") or []) if isinstance(f, dict)]
    blob = " ".join(str(f.get("label") or "") + " " + str(f.get("name") or "") for f in fields).lower()
    if any(h in blob for h in CONNECT_HINTS):
        return True
    if fields:
        return False
    text = (probe.get("text") or "").lower()
    return any(h in text for h in CONNECT_HINTS)


# Kotak pencarian bukan form pendaftaran. Halaman beranda make.fun punya satu
# input `Search make.fun` dan dulu diklasifikasi "form-only" — padahal tidak ada
# yang bisa diisi untuk ikut program.
SEARCH_HINTS = ("search", "cari", "find", "query", "filter")


def _is_search(f: dict) -> bool:
    if (f.get("type") or "").lower() == "search":
        return True
    blob = (str(f.get("label") or "") + " " + str(f.get("name") or "") + " "
            + str(f.get("placeholder") or "") + " " + str(f.get("id") or "")).lower()
    return any(h in blob for h in SEARCH_HINTS)


def _real_fields(probe: dict) -> list[dict]:
    """Field yang bisa diisi untuk ikut program. Anchor/button/pencarian bukan."""
    out = []
    for f in probe.get("fields") or []:
        if not isinstance(f, dict):
            continue
        tag = (f.get("tag") or "").lower()
        if tag in INPUT_TAGS and not _is_search(f):
            out.append(f)
    return out


def _is_dead(probe: dict) -> bool:
    """Halaman tidak ada — cek title DULU.

    Probe make.fun mengembalikan title "Page not found | make.fun" dan text
    "This page does not exist", tapi `text[:200]` berisi header navigasi
    ("make.fun / Theme: System / Sign in ...") sehingga cek 404 di 200 char
    pertama meleset. Title adalah sinyal paling andal.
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
    """Klasifikasi kasar tanpa LLM."""
    if not probe:
        return "dead"
    cf = probe.get("cf")
    text = (probe.get("text") or "").lower()
    if cf and cf not in ("clear", ""):
        return "cf-blocked"
    # Snapshot KOSONG (nol elemen, nol teks, nol judul) = probe gagal ambil
    # halaman, BUKAN halaman mati. Kasus nyata: survey.zohopublic.com.cn
    # balas HTTP 200 (15 KB) tapi snapshot aa kosong — dulu dicap "dead".
    # Halaman mati selalu punya judul ("Page not found") atau teks.
    if not text and not (probe.get("title") or "").strip() and not (probe.get("fields") or []):
        return "ambiguous"
    # dead SEBELUM cek field: halaman 404 tetap punya anchor navigasi
    if not text or _is_dead(probe):
        return "dead"
    # Deteksi wallet memakai SEMUA elemen interaktif: tombol "Connect Wallet"
    # adalah <button>, bukan field isian — kalau hanya input yang dilihat,
    # halaman wallet jatuh ke "ambiguous".
    # Wallet hanya kalau ada AJAKAN connect (elemen dulu, teks cadangan).
    # Sekadar kata "wallet" di judul halaman produk bukan gate koneksi.
    if _has_connect(probe):
        return "wallet-page"
    fields = _real_fields(probe)
    if fields:
        # Satu kotak email + kata "subscribe/newsletter" = langganan, bukan program.
        return "newsletter-only" if _is_newsletter(probe) else "form-only"
    return "ambiguous"


# ── Resolver URL infra → URL proyek ─────────────────────────────────────────
# Kartu dari kanal airdrop sering HANYA memuat link x.com/t.me. `is_infra()`
# membuang link itu, jadi kartu tersebut tak pernah diprobe dan tak pernah
# punya jejak apa pun — hilang diam-diam dari pipeline (22 kartu per 30 Nov).
# Resolver membaca isi postingan itu sendiri (read-only, nol session, nol
# browser) dan mengambil URL proyek yang disebut di dalamnya.
RESOLVE_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
# Host yang tidak mungkin jadi tujuan program. Bedanya dengan is_infra():
# is_infra() memutuskan "boleh diprobe atau tidak", NOISE memutuskan "layak
# dikembalikan sebagai hasil resolve atau tidak".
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
    """x.com/<user>/status/<id> atau t.me/<chan>/<msg> → {text, urls, author}.

    Balik None kalau bukan URL yang bisa dibaca atau tidak ada URL proyek.
    Media (pic.x.com / t.co ke /video/1) dibuang: itu lampiran, bukan tujuan.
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

    # Telegram Mini App: t.me/<bot>/<app>?startapp=... atau t.me/<bot>/app
    # Ini pintu masuk program, tapi BUKAN halaman web — browser probe tidak
    # bisa membukanya. Dikembalikan sebagai kind khusus supaya kartu tetap
    # dapat verdict (dulu: dibuang diam-diam, nol jejak).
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
    """Cari URL proyek dari link infra kartu. Balik (url, meta) atau ("", None)."""
    for u in links:
        if not isinstance(u, str) or not u.startswith("http") or not is_infra(u):
            continue
        got = resolve_infra_url(u)
        if got and got.get("urls"):
            return got["urls"][0], got
        if got and got.get("kind"):
            return "", got  # mis. mini-app: ada tujuan, tapi bukan halaman web
    return "", None


def probe_card(card_id: int, url: str) -> dict:
    env = dict(os.environ, DISPLAY=":99", AIRDROP_HOME="./data/aa-home")
    try:
        r = subprocess.run([AA_BIN, "quest", "probe", url, "--identity", "executor1"],
                           capture_output=True, text=True, timeout=PROBE_TIMEOUT, env=env)
        out = r.stdout
    except subprocess.TimeoutExpired:
        return {}
    # P1-9: dulu cari persis '{\n  "ok"' (indent 2 spasi) — envelope aa berubah
    # indentasi = probe buta permanen. Sekarang: coba tiap '{' di awal baris, dari belakang.
    dec = json.JSONDecoder()
    for i in range(len(out) - 1, -1, -1):
        if out[i] == "{" and (i == 0 or out[i - 1] == "\n"):
            try:
                d, _ = dec.raw_decode(out[i:])  # abaikan ekor setelah objek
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
        # anti-tabrakan dgn hat-exec — eksekusi sedang jalan = skip run ini
        lock = float(setting(db, "exec_lock", "0") or 0)
        if lock and (db_locked_recently(lock)):
            return 0

        rows = db.execute(
            "SELECT id, name, links_json FROM opportunities "
            "WHERE tier IN ('S','A') AND status='new' "
            "AND (llm_evaluated IS NULL OR llm_evaluated != 'rejected')").fetchall()
        cands = []
        pending = []  # tujuan ada tapi tidak bisa diprobe (mini-app / bot-only)
        reprobed = []  # verdict lama dibuang karena link kartu berubah
        for cid, name, lj in rows:
            forced = cid in FORCE_IDS
            links = json.loads(lj or "[]")
            good = [u for u in links if isinstance(u, str) and u.startswith("http") and not is_infra(u)]
            if not forced and (setting(db, f"template_probe:{cid}") or setting(db, f"probe_escalate:{cid}")):
                # Verdict `no-target`/`mini-app` lahir dari KEADAAN LINK saat itu,
                # bukan dari halaman. Kalau kartu belakangan dapat link proyek
                # nyata (rescore/merge/edit), verdict lama bukan lagi alasan
                # melewatinya — tanpa ini kartu terkunci selamanya.
                stale = False
                if good:
                    try:
                        prev = json.loads(setting(db, f"template_probe:{cid}") or "{}")
                    except ValueError:
                        prev = {}
                    stale = prev.get("verdict") in ("no-target", "mini-app")
                if not stale:
                    continue  # sudah diprobe / sudah dieskalasi — jangan loop tiap run
                reprobed.append(f"♻️ {name}: verdict lama (no-target/mini-app) dibuang — kartu sudah punya link nyata")
            resolved_from = None
            unresolved = None
            if not good:
                # Kartu ber-link infra saja (x.com/t.me) tidak pernah diprobe
                # dan tidak meninggalkan jejak apa pun. Baca isi postingannya,
                # ambil URL proyek yang disebut di dalamnya.
                url, meta = resolve_card_urls(links)
                if url:
                    good = [url]
                    resolved_from = meta
                elif meta and meta.get("kind") == "mini-app":
                    # Tujuan ada, tapi pintunya Mini App Telegram — bukan halaman
                    # web. Tanpa cabang ini kartu hilang tanpa verdict.
                    unresolved = "mini-app"
                elif forced:
                    # Reprope paksa: kartu yang URL-nya semuanya infra tetap boleh
                    # dicek (mis. halaman koleksi OpenSea) — ambil link pertama apa pun.
                    good = [u for u in links if isinstance(u, str) and u.startswith("http")]
                else:
                    # Postingan terbaca tapi tidak menyebut URL proyek sama sekali
                    # (pengumuman / media saja). Dulu kartu ini hilang tanpa jejak;
                    # sekarang dapat verdict jujur "no-target".
                    unresolved = "no-target"
            if good:
                cands.append((cid, name, good[0], resolved_from))
            elif unresolved:
                pending.append((cid, name, unresolved))
        if not cands and not pending:
            return 0

        results = []
        for cid, name, url, resolved_from in cands[:MAX_CARDS]:
            # eskalasi: hitung probe sebelumnya
            prev = setting(db, f"probe_count:{cid}", "0")
            n_prev = int(prev or 0)
            data = probe_card(cid, url)
            verdict = classify(data)
            n_new = n_prev + 1
            record = {"verdict": verdict, "probed_at": now_iso(), "url": url,
                      "title": (data.get("title") or "")[:80],
                      # `fields` = field yang BISA DIISI (bukan 25 anchor navbar).
                      # Angka mentah disimpan terpisah supaya tidak menyesatkan.
                      "fields": len(_real_fields(data)),
                      "elements": len(data.get("fields") or []),
                      "cf": data.get("cf"), "n_probe": n_new,
                      "screenshot": (data.get("screenshot") or "").split("/")[-1]}
            if resolved_from:
                # Jejak: URL ini hasil resolve dari postingan, bukan link asli
                # kartu. Tanpa ini, verdict terlihat seolah diprobe dari link kartu.
                record["resolved_from"] = {"via": resolved_from.get("via"),
                                           "author": resolved_from.get("author"),
                                           "text": (resolved_from.get("text") or "")[:200]}
            # eskalasi kalau 2x ambigu
            if verdict == "ambiguous" and n_new >= 2:
                record["escalated"] = True
                db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                           (f"probe_escalate:{cid}", json.dumps(record)))
                # Satu kartu = satu verdict. Tanpa hapus ini, template_probe lama
                # (mis. wallet-page) tetap terbaca UI padahal kartu sudah dieskalasi
                # — kartu #90 sempat punya dua state sekaligus.
                db.execute("DELETE FROM settings WHERE key=?", (f"template_probe:{cid}",))
                send_tg(f"🧩 <b>{name}</b> susah di-mapping otomatis (2x probe ambigu) — "
                        f"minta bantuan Hermes agent untuk peta template. Kartu #{cid}.")
            else:
                db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                           (f"template_probe:{cid}", json.dumps(record)))
                db.execute("DELETE FROM settings WHERE key=?", (f"probe_escalate:{cid}",))
            db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                       (f"probe_count:{cid}", str(n_new)))
            db.commit()
            results.append(f"🔍 {name}: {verdict}" + (" (eskalasi → Hermes)" if record.get("escalated") else ""))

        for cid, name, kind in pending:
            prev = setting(db, f"probe_count:{cid}", "0")
            note = ("tujuan program hanya bisa dibuka lewat Mini App/bot Telegram — "
                    "bukan halaman web, tidak bisa diprobe headless") if kind == "mini-app" else \
                   ("postingan sumber tidak menyebut URL proyek — tidak ada halaman untuk diprobe")
            record = {"verdict": kind, "probed_at": now_iso(), "url": "",
                      "title": "", "fields": 0, "elements": 0, "cf": None,
                      "n_probe": int(prev or 0) + 1, "note": note}
            db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                       (f"template_probe:{cid}", json.dumps(record)))
            db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                       (f"probe_count:{cid}", str(record["n_probe"])))
            db.commit()
            results.append(f"📱 {name}: {kind}" if kind == "mini-app"
                           else f"🔗 {name}: {kind} (postingan tanpa URL proyek)")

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
