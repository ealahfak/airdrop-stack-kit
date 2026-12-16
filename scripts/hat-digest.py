#!/usr/bin/python3
"""Digest harian v2 (port dari v1 daily_digest.py) — no-agent cron, deliver telegram.

Selisih dengan v1:
  * DB v2 (.), bukan v1 yang sudah disapu.
  * "Kelar hari ini" dibaca dari `tasks.last_done_date` + `task_logs` — di v2
    centang manual TIDAK menulis task_logs (itu khusus hook runner otomasi),
    jadi v1 yang cuma baca task_logs akan selalu bilang "belum ada centang".
  * Day = WIB (Asia/Jakarta), konsisten dengan src/lib/day.ts. JANGAN pakai
    datetime.now() mentah: host TZ bisa UTC → tanggal meleset 7 jam.
  * Kesehatan job + alert digabung dari hat-digest (satu digest pagi, bukan dua).
  * Kirim via bot tracker ke grup Universe thread 9; gagal → stdout cron.

Read-only untuk semua tabel kecuali settings job_ok:digest (tanda sehat).
"""
import json
import os
import re
import sqlite3
import sys
import urllib.request
from datetime import datetime, timedelta, timezone

DB = os.environ.get("HAT_DB") or "./data/airdrop.db"
# HAT_DB: override sandbox. Tanpa ini digest TIDAK BISA diuji pada salinan DB —
# gate yang tidak bisa diarahkan ke fixture hanya bisa diuji di data produksi.
ENV = "./.env.local"
WIB = timezone(timedelta(hours=7))
HARI = ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"]
BULAN = ["Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des"]

# Batas umur job (menit) — SATU sumber: hat_common.MAX_AGE_MIN (F0-B 30 Nov).
# Dulu tabel ini disalin di digest DAN di-hardcode 2 job di heartbeat; salinan
# yang menyimpang = job mati senyap. Sekarang impor.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hat_common import MAX_AGE_MIN, job_health as _job_health  # noqa: E402
# CATATAN 30 Nov 2026: digest.py v1 punya ambang terpisah `poll_stale` (poll beku
# >2 jam = mati). TIDAK diport — `poll` di sini sudah 15m dan job_health memakai
# timestamp terbaru job_ok/job_fail (fix P1-16), jadi poll beku 3 jam sudah masuk
# `dead` lewat limit 15m. Ambang 120m cuma duplikat yang lebih longgar.


def week_start(day: str) -> str:
    """Senin (WIB) dari tanggal YYYY-MM-DD — cermin weekStartOf() di src/lib/day.ts."""
    d = datetime.strptime(day, "%Y-%m-%d")
    return (d - timedelta(days=(d.weekday() % 7))).strftime("%Y-%m-%d")


def task_done(freq: str, last_done, today: str) -> bool:
    """Cermin taskDone(): once = permanen, weekly = sejak Senin, daily = hari ini."""
    if not last_done:
        return False
    if freq == "once":
        return True
    if freq == "weekly":
        return last_done >= week_start(today)
    return last_done == today


def job_health(con, now_utc):
    """Kesehatan per-job — SATU implementasi di hat_common (F0-B 30 Nov).

    Dulu fungsi ini hidup di sini DAN heartbeat punya versi hardcode 2 job;
    keduanya menyimpang. Sekarang delegasi supaya mustahil berbeda.
    """
    return _job_health(con, now_utc)


def main() -> int:
    # F0-E (30 Nov): `--dry` mencetak digest ke stdout tanpa mengirim ke grup
    # dan tanpa menulis job_ok:digest. Dipakai untuk verifikasi manual.
    dry = "--dry" in sys.argv
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    now_wib = datetime.now(WIB)
    now_utc = datetime.now(timezone.utc)
    today = now_wib.strftime("%Y-%m-%d")
    since = (now_utc - timedelta(hours=24)).isoformat()

    L = [f"📊 DIGEST — {HARI[now_wib.weekday()]}, {now_wib.day} {BULAN[now_wib.month - 1]} {now_wib.year}", ""]

    # --- ✅ kelar hari ini: centang manual (last_done_date) + hook otomasi (task_logs) ---
    done = con.execute(
        """SELECT p.name, t.title, t.freq, t.last_done_date,
                  (SELECT MAX(tl.auto) FROM task_logs tl WHERE tl.task_id=t.id AND tl.day=?) auto_today
             FROM tasks t JOIN projects p ON p.id=t.project_id
            WHERE p.status='active' ORDER BY p.name, t.id""",
        (today,),
    ).fetchall()
    done_rows = [r for r in done if task_done(r["freq"], r["last_done_date"], today) or r["auto_today"]]
    L.append(f"✅ KELAR HARI INI ({len(done_rows)}/{len(done)})")
    if done_rows:
        by_proj = {}
        for r in done_rows:
            tag = " ⚡" if r["auto_today"] else ""
            by_proj.setdefault(r["name"], []).append(f"{r['title']}{tag}")
        for name, items in by_proj.items():
            L.append(f"• {name} — {' · '.join(items)}")
    else:
        L.append("• (belum ada centang hari ini)")
    L.append("")

    # --- ⏳ due belum kelar ---
    due = [r for r in done if not (task_done(r["freq"], r["last_done_date"], today) or r["auto_today"])]
    L.append("⏳ DUE BELUM KELAR")
    if due:
        by_proj = {}
        for r in due:
            last = f" (terakhir {r['last_done_date'][5:].replace('-', '/')})" if r["last_done_date"] else ""
            by_proj.setdefault(r["name"], []).append(f"{r['title']}{last}")
        for name, items in by_proj.items():
            L.append(f"• {name} — {' · '.join(items)}")
    else:
        L.append("• nol — semua task kelar 🎉")
    L.append("")

    # --- kartu 24 jam ---
    new_cards = con.execute("SELECT COUNT(*) FROM opportunities WHERE created_at >= ?", (since,)).fetchone()[0]
    pending = con.execute("SELECT COUNT(*) FROM opportunities WHERE status='new'").fetchone()[0]
    acc = con.execute("SELECT COUNT(*) FROM opportunities WHERE status='acc'").fetchone()[0]
    garap = con.execute("SELECT COUNT(*) FROM opportunities WHERE status='garap'").fetchone()[0]
    L.append(f"🆕 Kartu baru 24 jam: {new_cards} · menunggu: {pending} · ACC: {acc} · garapan: {garap}")
    L.append("")

    # --- 🙋 butuh operator ---
    L.append("🙋 BUTUH LO")
    need = []
    try:
        q = con.execute("SELECT COUNT(*) FROM opportunities WHERE status='garap' AND outcome IS NULL").fetchone()[0]
        if q:
            need.append(f"🎯 {q} garapan belum ada outcome (isi di UI)")
    except sqlite3.Error:
        pass
    # ── P1: hitungan harus mencerminkan beban KERJA, bukan sisa baris di settings.
    # Dulu `COUNT(*) WHERE key LIKE 'probe_escalate:%'` menghitung kartu yang sudah
    # ditutup (status dup/skip/done) — digest bilang "1 kartu nunggu review" padahal
    # kartu #90 sudah dup berhari-hari. Sekarang tiap baris di-join ke kartunya dan
    # hanya dihitung kalau kartunya masih hidup (new/acc/garap).
    try:
        rows = con.execute("SELECT key FROM settings WHERE key LIKE 'probe_escalate:%'").fetchall()
        hidup = []
        for (k,) in rows:
            try:
                cid = int(k.split(":", 1)[1])
            except (ValueError, IndexError):
                continue
            r = con.execute("SELECT name, status FROM opportunities WHERE id=?", (cid,)).fetchone()
            if r and (r[1] or "") in ("new", "acc", "garap"):
                hidup.append(f"#{cid} {r[0]}")
        if hidup:
            need.append(f"🧩 {len(hidup)} kartu eskalasi probe nunggu review — {', '.join(hidup[:3])}")
    except sqlite3.Error:
        pass
    try:
        # template_stale hanya "perlu rewrite" kalau sudah DIPARKIR (count>=3).
        # count 1-2 = preflight gagal sesaat, tidak butuh tangan operator.
        rows = con.execute("SELECT key, value FROM settings WHERE key LIKE 'template_stale:%'").fetchall()
        parkir = []
        for k, v in rows:
            try:
                n = int((json.loads(v or "{}") or {}).get("count", 0))
            except (ValueError, TypeError):
                n = 0
            if n >= 3:
                parkir.append(k.split(":", 1)[1])
        if parkir:
            need.append(f"🛠️ {len(parkir)} template diparkir (3x stale) — perlu rewrite: {', '.join(parkir[:3])}")
    except sqlite3.Error:
        pass
    L.extend([f"• {x}" for x in need] if need else ["• nol — nggak ada yang nunggu lo"])
    L.append("")

    # --- ℹ️ sistem ---
    L.append("ℹ️ SISTEM")
    eng = dict(con.execute("SELECT key, value FROM settings WHERE key LIKE 'engine%'").fetchall())
    exec_en = dict(con.execute("SELECT key, value FROM settings WHERE key IN ('exec_enabled','exec_lock','exec_fail_streak','exec_daily_max')").fetchall())
    L.append(f"• Engine: {'MATI' if eng.get('engine_enabled') != '1' else eng.get('engine_mode', '?') + ' nyala'}")
    streak = exec_en.get("exec_fail_streak") or "0"
    lock = exec_en.get("exec_lock") or "0"
    lock_txt = ""
    try:
        lf = float(lock)
        if lf and (datetime.now().timestamp() - lf) < 900:
            lock_txt = " · 🔒 lock aktif"
    except (TypeError, ValueError):
        pass
    L.append(f"• Executor: {'ON' if exec_en.get('exec_enabled') == '1' else 'OFF'} · max {exec_en.get('exec_daily_max', '?')}/hari · streak {streak}{lock_txt}")

    # --- kesehatan job (gabungan hat-digest) ---
    dead, never, fails = job_health(con, now_utc)
    alerts = []
    try:
        # Hanya alert 24 jam terakhir: alert poll lama (mis. "userbot belum login"
        # 27 Nov) sudah tidak berlaku tapi acked=0 → dulu nongol tiap digest
        # selamanya. Alert >24 jam tetap di DB untuk audit, tidak di-spam.
        alerts = con.execute(
            "SELECT level, message FROM alerts WHERE acked=0 AND created_at >= ? "
            "ORDER BY id DESC LIMIT 3",
            (since,),
        ).fetchall()
    except sqlite3.Error:
        pass
    con.close()

    L.append("")
    if dead:
        L.append(f"🚨 job mati/basi ({len(dead)}): " + " · ".join(dead))
    else:
        L.append("✅ semua job hidup sesuai jadwal")
    if fails:
        L.append(f"🟠 job jalan tapi gagal: {' · '.join(fails)}")
    if never:
        L.append(f"⚪ belum pernah lapor: {' · '.join(never)}")
    if alerts:
        L.append("")
        L.append("⚠️ Alert belum di-ack:")
        for lvl, m in alerts:
            L.append(f"• [{lvl}] {str(m)[:100]}")

    TEXT = "\n".join(L)

    # kirim via bot tracker (grup Universe thread 9)
    # HAT_DIGEST_DRY=1 / `--dry` → cetak saja, jangan kirim, JANGAN tandai sehat.
    # F0-E: dulu tanda sehat ditulis SEBELUM percobaan kirim, jadi digest yang
    # gagal terkirim tetap dilaporkan "ok" ke heartbeat.
    if dry or os.environ.get("HAT_DIGEST_DRY") == "1":
        print(TEXT)
        return 0
    try:
        env = {}
        for line in open(ENV):
            m = re.match(r"^([A-Z_]+)=(.*)$", line.strip())
            if m:
                env[m.group(1)] = m.group(2)
        payload = {"chat_id": env["TELEGRAM_CHAT_ID"], "text": TEXT}
        if env.get("TELEGRAM_THREAD_ID"):
            payload["message_thread_id"] = int(env["TELEGRAM_THREAD_ID"])
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{env['TELEGRAM_BOT_TOKEN']}/sendMessage",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )
        urllib.request.urlopen(req, timeout=15)
    except Exception as e:
        print(f"(fallback: kirim grup gagal — {type(e).__name__}: {e})")
        print(TEXT)
        return 1  # gagal kirim = gagal, jangan tandai sehat

    # tanda sehat — hanya setelah kirim SUKSES
    try:
        w = sqlite3.connect(DB, timeout=10)
        w.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('job_ok:digest',?)",
                  (datetime.now(timezone.utc).isoformat(),))
        w.commit()
        w.close()
    except Exception:
        pass
    return 0  # terkirim — sunyi


if __name__ == "__main__":
    sys.exit(main())
