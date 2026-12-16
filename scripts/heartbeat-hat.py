#!/usr/bin/python3
"""Heartbeat hermes-airdrop-tracker — alarm-first (K3).
Sehat  -> exit 0, output kosong (cron silent, tidak dikirim).
Anomali-> exit 1, baris ALARM dicetak -> cron deliver telegram.
--test -> paksa alarm uji (bukti jalur delivery).
"""
import os, subprocess, sqlite3, sys, shutil, urllib.request
from datetime import datetime, timezone, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hat_common import job_health, parse_ts  # noqa: E402

PROJECT = "."
DB = os.environ.get("HAT_DB") or f"{PROJECT}/data/airdrop.db"
UNIT = "hermes-airdrop-tracker"
alarms = []
pending_marks = []  # gate_notified:<id> yang perlu ditulis setelah alarm terkirim

def now_utc(): return datetime.now(timezone.utc)

def check_service():
    r = subprocess.run(["systemctl", "--user", "is-active", UNIT], capture_output=True, text=True)
    if r.stdout.strip() != "active":
        alarms.append(f"🚨 service {UNIT} = {r.stdout.strip() or '??'} (harus active)")

def check_health():
    try:
        code = urllib.request.urlopen("http://127.0.0.1:3112/api/health", timeout=10).status
        if code != 200:
            alarms.append(f"🚨 /api/health = {code} (harus 200)")
    except Exception as e:
        alarms.append(f"🚨 /api/health tak terjangkau: {type(e).__name__}")

def check_db():
    try:
        c = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
        if c.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            alarms.append("🚨 DB integrity_check != ok")
        c.close()
    except Exception as e:
        alarms.append(f"🚨 DB tak bisa dibaca: {type(e).__name__}")

def check_jobs():
    """Semua job hat-* (F0-B 30 Nov).

    Dulu fungsi ini cuma menjaga `poll` + `retensi` dengan ambang hardcode,
    sementara 11 job lain bisa mati total tanpa satu baris alarm. Sekarang
    memakai hat_common.job_health — SATU tabel ambang yang sama dengan digest.
    """
    try:
        c = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
        dead, never, fails = job_health(c, now_utc())
        c.close()
    except Exception as e:
        alarms.append(f"🚨 job_health gagal dibaca: {type(e).__name__}")
        return
    if dead:
        alarms.append("🚨 job BASI: " + ", ".join(dead))
    if never:
        alarms.append("🚨 job belum pernah lapor: " + ", ".join(never))
    if fails:
        alarms.append("🟠 job gagal terakhir: " + ", ".join(fails))

def check_botpoll():
    """Gerbang approval lewat bot tracker — kalau poller mati, `approve` dari TG bisu."""
    try:
        c = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
        v = c.execute("SELECT value FROM settings WHERE key='job_ok:botpoll'").fetchone()
        c.close()
    except Exception:
        return
    if v is None:
        alarms.append("🟠 job botpoll BELUM PERNAH lapor (approve via TG belum terbukti)")
        return
    try:
        age_m = (now_utc() - datetime.fromisoformat(str(v[0]).replace("Z", "+00:00"))).total_seconds() / 60
    except ValueError:
        return
    if age_m > 15:
        alarms.append(f"🚨 botpoll beku {age_m:.0f} menit — perintah approve/stop dari Telegram TIDAK terbaca")

def check_llm():
    """Breaker LLM (F9b 1 Des). Semua lane LLM (eval/missions/research/updates/
    enrich) berhenti mencoba setelah breaker >= 10 DAN tetap `return 0`, jadi
    `job_ok` tetap ditandai sehat — heartbeat lama buta total terhadap lane LLM
    yang mati. Sekarang provider tunggal (provider-b), jadi ini jalur paling
    mungkin gagal. Dedup 6 jam supaya tidak spam tiap 15 menit.
    """
    try:
        c = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
        row = c.execute("SELECT value FROM settings WHERE key='llm_breaker_fails'").fetchone()
        en = c.execute("SELECT value FROM settings WHERE key='llm_enabled'").fetchone()
        sent = c.execute("SELECT value FROM settings WHERE key='llm_alarm_sent'").fetchone()
        c.close()
    except Exception:
        return
    if en is None or str(en[0]) != "1":
        return  # lane LLM dimatikan sengaja — bukan alarm
    try:
        n = int(str(row[0])) if row else 0
    except (TypeError, ValueError):
        n = 0
    if n < 5:
        return
    if n >= 10:
        if sent:
            prev = parse_ts(sent[0])
            if prev is not None and (now_utc() - prev).total_seconds() / 3600 < 6:
                return  # sudah diberitahukan <6 jam lalu
        alarms.append(
            f"🚨 LLM BREAKER TRIP {n}/10 — semua lane LLM BERHENTI mencoba "
            f"(eval/missions/research/updates/enrich). Provider: "
            f"{_setting('llm_provider')}/{_setting('llm_model')}. "
            f"Ganti model di Setelan atau reset breaker."
        )
        pending_marks.append("llm_alarm_sent")
    else:
        alarms.append(f"🟠 LLM breaker {n}/10 — kegagalan beruntun, lane masih mencoba")


def _setting(key):
    try:
        c = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
        r = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        c.close()
        return r[0] if r else "?"
    except Exception:
        return "?"


def _literals(path, n=4, min_len=12):
    """Ambil sidik ISI dari file sumber — untuk membuktikan build memuat kodenya.

    Bukan mtime (bisa berubah karena checkout/touch tanpa isi berubah), bukan
    nama identifier (di-minify), bukan komentar (dibuang bundler).

    Urutan WAJIB: bersihkan komentar → kumpulkan specifier import → ekstrak
    literal → FILTER → baru sampling. Sampling sebelum filter pernah memilih
    fragmen kode yang kemudian ditolak, sehingga perubahan di akhir file tidak
    pernah terwakili dan mutan lolos.
    """
    import re as _re
    try:
        txt = path.read_text(errors="ignore")
    except OSError:
        return []
    bersih = _re.sub(r"/\*.*?\*/", "", txt, flags=_re.S)
    bersih = _re.sub(r"(?m)^\s*//.*$", "", bersih)
    bersih = _re.sub(r"\s//\s[^'\"\n]*$", "", bersih, flags=_re.M)

    spec = set(_re.findall(r'(?:from|require\()\s*[\'"]([^\'"]+)[\'"]', bersih))
    spec |= set(_re.findall(r'^\s*import\s+[\'"]([^\'"]+)[\'"]', bersih, flags=_re.M))

    lits = _re.findall(r'"([^"\\\n]{%d,60})"' % min_len, bersih)
    lits += _re.findall(r"'([^'\\\n]{%d,60})'" % min_len, bersih)

    uniq = []
    for l in lits:
        if l in spec or l in uniq:
            continue
        if l.startswith(("http://", "https://", "@/", "./", "../")):
            continue
        if l.endswith((".ts", ".tsx", ".js", ".jsx", ".mjs", ".css", ".json")):
            continue
        if any(c in l for c in "(){};=<>|&"):
            continue
        if bersih.count(l) > 1:      # muncul >1x → bisa datang dari tempat lain
            continue
        uniq.append(l)

    if len(uniq) <= n:
        return uniq
    idx = sorted({int(i * (len(uniq) - 1) / (n - 1)) for i in range(n)})
    return [uniq[i] for i in idx]


def _in_build(project, sidik):
    """True kalau SEMUA sidik ditemukan di artefak build. None = tak dapat dinilai."""
    if not sidik:
        return None
    for lit in sidik:
        r = subprocess.run(
            ["grep", "-rlF", "--include=*.js", "--", lit,
             str(Path(project) / ".next/server"), str(Path(project) / ".next/static")],
            capture_output=True, text=True)
        if not r.stdout.strip():
            return False
    return True


def check_build(project=None):
    """Build basi = service menjalankan kode LAMA tanpa satu pun alarm.

    AUDIT 1 Des: versi mtime-saja menuduh build yang isinya SUDAH benar (3 file
    dilaporkan basi padahal `git diff HEAD` kosong dan literal SQL-nya ada 4x di
    .next/server). Mtime hanya MEMICU pemeriksaan; keputusan dari ISI.
    """
    project = Path(project or PROJECT)
    build = project / ".next/BUILD_ID"
    if not build.exists():
        alarms.append("🚨 .next/BUILD_ID tidak ada — service tak punya build")
        return
    b_ts = build.stat().st_mtime
    basi, tak_pasti = [], []
    for root in (project / "src", project / "next.config.ts", project / "package.json"):
        if not root.exists():
            continue
        files = [root] if root.is_file() else [
            p for p in root.rglob("*") if p.suffix in (".ts", ".tsx", ".js", ".mjs", ".json", ".css")]
        for f in files:
            try:
                # Jendela 30 dtk (dulu 120): cukup menutup balapan build, tapi
                # edit yang jatuh <2 menit setelah build TIDAK lagi lolos diam.
                # Gate F0-I menyetel mtime probe = BUILD_ID + 31 supaya uji
                # negatifnya deterministik (dulu flaky: run <120 dtk setelah
                # build selalu "SENYAP" → gate merah palsu tiap habis deploy).
                if f.stat().st_mtime - b_ts <= 30:
                    continue
            except OSError:
                continue
            v = _in_build(project, _literals(f))
            if v is False:
                basi.append(str(f.relative_to(project)))
            elif v is None:
                tak_pasti.append(str(f.relative_to(project)))
    if basi:
        alarms.append(
            f"🚨 build BASI: isi {', '.join(basi[:3])} TIDAK ada di artefak build "
            f"— service menjalankan kode lama (jalankan: npx next build && "
            f"systemctl --user restart {UNIT})")


def check_disk():
    du = shutil.disk_usage("/")
    pct = round(du.used / du.total * 100, 1)
    if pct > 85:
        alarms.append(f"🚨 disk root {pct}% terpakai")

def check_exec():
    """P1-2: lane executor juga harus dilihat — dulu heartbeat cuma tahu service+DB."""
    c = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    get = lambda k: (c.execute("SELECT value FROM settings WHERE key=?", (k,)).fetchone() or [None])[0]
    enabled = get("exec_enabled")
    streak = get("exec_fail_streak")
    lock = get("exec_lock")
    last = c.execute("SELECT at FROM exec_events ORDER BY id DESC LIMIT 1").fetchone()
    c.close()
    if enabled == "1":
        # Antrean kosong = hat-exec keluar senyap di gate 6 (nol event) — itu SEHAT,
        # bukan beku. Alarm beku hanya sah kalau ada kartu acc yang menunggu.
        c2 = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
        acc = c2.execute("SELECT COUNT(*) FROM opportunities WHERE status='acc'").fetchone()[0]
        c2.close()
        if acc == 0:
            pass  # nol kerja menunggu — diam adalah jawaban benar
        elif last is None:
            alarms.append(f"🚨 exec_enabled=1, {acc} kartu acc, tapi exec_events KOSONG (lane tak pernah jalan)")
        else:
            age_m = (now_utc() - datetime.fromisoformat(last[0].replace("Z", "+00:00"))).total_seconds() / 60
            if age_m > 90:
                alarms.append(f"🚨 executor beku {age_m:.0f} menit (cron 15m, harus <90m)")
    try:
        if streak and int(streak) >= 3:
            alarms.append(f"🟠 exec_fail_streak={streak} (3+ gagal beruntun)")
    except ValueError:
        alarms.append(f"🟠 exec_fail_streak bukan angka: {streak!r}")
    if lock:
        try:
            lk = float(lock)
            left = lk - now_utc().timestamp()
            if left > 3600:
                alarms.append(f"🟠 exec_lock nyangkut {left/60:.0f} menit ke depan — executor terkunci")
        except ValueError:
            pass
    try:
        c = sqlite3.connect("file:./data/aa-home/data/state.sqlite3?mode=ro", uri=True)
        rows = c.execute("SELECT id, kind, summary, created_at FROM gates WHERE status='pending' ORDER BY id").fetchall()
        c.close()
        # F0-C (30 Nov): dedup. Dulu gate yang sama dicetak tiap 15 menit —
        # 50 file output/hari dengan isi identik, alarm sungguhan tenggelam.
        # Sekarang: sekali per gate, lalu eskalasi ulang tiap 24 jam.
        seen = {}
        try:
            m = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
            for k, v in m.execute("SELECT key, value FROM settings WHERE key LIKE 'gate_notified:%'").fetchall():
                seen[k.split(":", 1)[1]] = v
            m.close()
        except Exception:
            pass
        for gid, kind, summary, created in rows:
            # F0-C2 (30 Nov): pakai parse_ts, bukan fromisoformat mentah.
            # `gates.created_at` bisa ditulis tanpa zona (SQLite datetime('now'));
            # fromisoformat menghasilkan datetime NAIVE → `now_utc() - naive`
            # raise TypeError, bukan ValueError, sehingga handler lama meloloskannya
            # ke `except Exception: pass` di level fungsi = SEMUA gate senyap.
            ts = parse_ts(created)
            if ts is None:
                continue
            age = (now_utc() - ts).total_seconds() / 60
            if age <= 120:
                continue
            last = seen.get(str(gid))
            if last:
                prev = parse_ts(last)
                if prev is not None and (now_utc() - prev).total_seconds() / 3600 < 24:
                    continue  # sudah diberitahukan <24 jam lalu
            alarms.append(f"🔐 gate #{gid} pending {age/60:.0f}j: {kind} — {(summary or '')[:80]}")
            pending_marks.append(f"gate_notified:{gid}")
    except Exception:
        pass  # DB agent absen = bukan urusan heartbeat


def _mark_gates_sent():
    """Catat gate yang sudah diberitahukan (dedup 24 jam)."""
    if not pending_marks:
        return
    try:
        c = sqlite3.connect(DB, timeout=10)
        now = now_utc().isoformat(timespec="seconds")
        c.executemany(
            "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            [(k, now) for k in pending_marks],
        )
        c.commit()
        c.close()
    except Exception as e:
        print(f"(gate_notified gagal ditulis: {type(e).__name__})")


if "--test" in sys.argv:
    alarms.append("🔔 ALARM UJI — jalur heartbeat→Telegram TERBUKTI. Abaikan.")
else:
    for f in (check_service, check_health, check_db, check_jobs, check_exec, check_botpoll, check_llm, check_disk, check_build):
        f()

if "--no-send" in sys.argv:
    # Mode uji: JANGAN PERNAH kirim, JANGAN tulis apa pun. Penjaga ini dulu
    # `if alarms and ...` — run uji yang kebetulan SEHAT jatuh ke jalur produksi
    # dan benar-benar mengirim ke grup operator (terbukti 1 Des: mutan gate F
    # mengirim alarm uji ke grup Universe). Penjaga mode uji tidak boleh
    # bergantung pada hasil pemeriksaan.
    if alarms:
        print("\n".join(alarms) + f"\n— heartbeat {now_utc().strftime('%Y-%m-%d %H:%MZ')}")
        sys.exit(1)
    sys.exit(0)

if alarms:
    # Ops A — kirim via bot tracker ke grup Universe thread 9 (fallback: stdout cron).
    # F0-C: kalau pengiriman bot BERHASIL, stdout dibuat KOSONG. Dulu alarm dicetak
    # lalu exit 0, jadi cron ikut mengirim teks yang sama → tiap alarm masuk 2x.
    body = "\n".join(alarms) + f"\n— heartbeat {now_utc().strftime('%Y-%m-%d %H:%MZ')}"
    try:
        env = {}
        for line in open("./.env.local"):
            m = __import__("re").match(r"^([A-Z_]+)=(.*)$", line.strip())
            if m:
                env[m.group(1)] = m.group(2)
        tok, chat, thread = env["TELEGRAM_BOT_TOKEN"], env["TELEGRAM_CHAT_ID"], env.get("TELEGRAM_THREAD_ID", "")
        import json as _json
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{tok}/sendMessage",
            data=_json.dumps({"chat_id": chat, "text": body,
                              **({"message_thread_id": int(thread)} if thread else {})}).encode(),
            headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=15)
        _mark_gates_sent()
        from hat_common import mark; mark("heartbeat", True, f"{len(alarms)} alarm terkirim")
        sys.exit(0)  # terkirim via bot tracker — stdout kosong, Hermes sunyi
    except Exception as e:
        print(body)
        print(f"(fallback: kirim grup gagal — {type(e).__name__})")
    sys.exit(1)

# sehat: sunyi, tapi tetap lapor sehat supaya digest tahu heartbeat hidup.
try:
    from hat_common import mark as _mark; _mark("heartbeat", True, "sehat")
except Exception:
    pass
sys.exit(0)
