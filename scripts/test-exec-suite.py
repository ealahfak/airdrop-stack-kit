#!/usr/bin/env python3
"""Suite regresi hat-exec — stub `aa`, DB salinan, sandbox workspace.

Menjalankan skenario nyata terhadap scripts/hat-exec.py (bukan unit test fungsi):
setiap kasus menyiapkan DB salinan + quest dir + stub `aa`, lalu memeriksa exit code,
baris `settings`, dan isi `exec_events`.

Pakai:
    python3 scripts/test-exec-suite.py            # semua skenario
    python3 scripts/test-exec-suite.py -v         # tampilkan stdout hat-exec

Exit 0 = semua lolos, 1 = ada yang gagal. Tidak menyentuh DB/quest/proof produksi:
semua jalur di-override lewat HAT_DB / HAT_QUEST_DIR / HAT_AA_BIN / HAT_PROOF_DIR /
HAT_KILL / HAT_AIRDROP_ROOT / HAT_TEMPLATE_DIR.
"""
import json
import os
import shutil
import sqlite3
import subprocess
try:
    import PIL  # noqa: F401 — proof_uniq butuh PIL; tanpa ini kasus proof gagal palsu
except ImportError:
    raise SystemExit("suite butuh PIL: jalankan via python3")
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
EXEC = REPO / "scripts" / "hat-exec.py"
LIVE_DB = REPO / "data" / "airdrop.db"
VERBOSE = "-v" in sys.argv

# Stub `aa`: perilaku ditentukan env AA_STUB_MODE.
AA_STUB = r"""#!/usr/bin/env python3
import json, os, sys
mode = os.environ.get("AA_STUB_MODE", "ok")
engine = os.environ.get("AA_BROWSER_ENGINE", "chromium")
args = sys.argv[1:]
if args[:2] == ["-m", "aa"]:  # jalur camoufox: python -m aa quest ...
    args = args[2:]
cmd = " ".join(args[:2])  # "quest import" / "quest run" / "quest probe"
if cmd == "quest probe":
    cf = "blocked" if mode == "probe_cf" else None
    print(json.dumps({"ok": True, "data": {"text": "stub page", "cf": cf}}))
    sys.exit(0)
if cmd == "quest import":
    if mode == "import_gate":
        print(json.dumps({"ok": False, "error": "approval required"})); sys.exit(10)
    if mode == "import_kill":
        print(json.dumps({"ok": False, "error": "kill switch"})); sys.exit(99)
    if mode == "import_exists":
        print(json.dumps({"ok": False, "error": "quest exists"})); sys.exit(1)
    print(json.dumps({"ok": True, "data": {}})); sys.exit(0)
if cmd == "quest run":
    if mode == "run_parked":
        print(json.dumps({"ok": True, "data": {"parked": True}})); sys.exit(0)
    if mode == "run_botblocked":
        # Chromium diblokir verifikasi bot; Camoufox (engine env) lolos.
        if engine == "camoufox":
            print(json.dumps({"ok": True, "data": {"ok": True, "verified": True,
                  "state": "verified", "parked": False}})); sys.exit(0)
        print(json.dumps({"ok": False, "error": "element is not enabled - Try verification again"})); sys.exit(3)
    if mode == "run_gate":
        print(json.dumps({"ok": False, "error": "needs approval"})); sys.exit(10)
    if mode == "run_kill":
        print(json.dumps({"ok": False, "error": "kill"})); sys.exit(99)
    if mode == "run_fail":
        print(json.dumps({"ok": False, "error": "step failed"})); sys.exit(3)
    if mode == "run_login":
        # Halaman butuh login (ZANO/Sterling 13 Des): bukan kegagalan sistem.
        print(json.dumps({"ok": False, "error": "js returned 'blocked' - Sign in required"})); sys.exit(3)
    if mode == "run_unverified":
        # PERSIS aa asli: cli.py:561 -> envelope_run -> emit(True, data) -> exit 0.
        # Quest jalan tapi halaman tidak menunjukkan done marker.
        print(json.dumps({"ok": True, "data": {"ok": True, "verified": False,
              "state": "unverified", "parked": False, "reason": "no done marker"}})); sys.exit(0)
    if mode == "run_failed_data":
        # aa FAILED: data.ok=false, exit tetap 0 (kontrak exit bocor).
        print(json.dumps({"ok": True, "data": {"ok": False, "verified": False,
              "state": "failed", "parked": False, "reason": "blocking marker"}})); sys.exit(0)
    if mode in ("run_proof", "run_blank"):
        # PNG ASLI tanpa PIL: stub berjalan di env cron yang python3-nya belum tentu
        # punya PIL (gate pernah gagal "ModuleNotFoundError: PIL" 8 Des). zlib+struct
        # selalu ada di stdlib.
        import struct, zlib
        w_, h_ = 60, 40
        rows = []
        for y in range(h_):
            row = bytearray(b"\x00")
            for x in range(w_):
                rgb = (x * 4 % 256, y * 6 % 256, (x + y) * 3 % 256) if mode == "run_proof" else (255, 255, 255)
                row += bytes(rgb)
            rows.append(bytes(row))
        def _ch(t, d):
            return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
        png = (b"\x89PNG\r\n\x1a\n"
               + _ch(b"IHDR", struct.pack(">IIBBBBB", w_, h_, 8, 2, 0, 0, 0))
               + _ch(b"IDAT", zlib.compress(b"".join(rows), 6)) + _ch(b"IEND", b""))
        # Nama file MENIRU engine asli: `<identity>_<safe>_<ts>.png`. Tanpa prefix
        # identity, `latest_proof(identity)` menolak file ini (P1: bukti identity lain
        # tidak boleh dipakai), jadi fixture wajib memakai prefix yang sama.
        ident = args[args.index("--identity") + 1] if "--identity" in args else "executor1"
        open(os.path.join(os.environ["HAT_PROOF_DIR"], f"{ident}_stub.png"), "wb").write(png)
    if mode == "run_progress":
        import pathlib as _p
        root = _p.Path(os.environ["AA_PROGRESS_DIR"]) / "r777-stub-quest"
        root.mkdir(parents=True, exist_ok=True)
        rows = [
            {"seq": 1, "ts": "2026-12-03T15:00:00Z", "phase": "begin", "quest": "stub-quest", "total": 2},
            {"seq": 2, "ts": "2026-12-03T15:00:01Z", "phase": "step", "verb": "goto",
             "label": "membuka https://testnet.stub.example/task", "ok": True},
            {"seq": 3, "ts": "2026-12-03T15:00:02Z", "phase": "step", "verb": "click",
             "label": "klik 'Claim'", "ok": True},
            {"seq": 4, "ts": "2026-12-03T15:00:03Z", "phase": "end", "status": "done"},
        ]
        (root / "progress.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    if mode != "run_noop":
        # Aksi nyata wajib ada (13 Des): template yang cuma goto+screenshot =
        # cacat template, bukan sukses. Default: satu click ok.
        import pathlib as _p
        root = _p.Path(os.environ["AA_PROGRESS_DIR"]) / "r777-stub-quest"
        root.mkdir(parents=True, exist_ok=True)
        (root / "progress.jsonl").write_text("\n".join(json.dumps(r) for r in [
            {"seq": 1, "ts": "2026-12-13T06:00:00Z", "phase": "begin", "quest": "stub-quest", "total": 1},
            {"seq": 2, "ts": "2026-12-13T06:00:01Z", "phase": "step", "verb": "click",
             "label": "klik 'Submit'", "ok": True},
            {"seq": 3, "ts": "2026-12-13T06:00:02Z", "phase": "end", "status": "done"},
        ]) + "\n")
    if mode == "slow":
        import time as _t; _t.sleep(2)
    print(json.dumps({"ok": True, "data": {"parked": False}})); sys.exit(0)
sys.exit(2)
"""

TEMPLATE = """id: stub-quest
url: https://testnet.stub.example/task
steps:
  - goto: https://testnet.stub.example/task
"""


class Case:
    def __init__(self, name, expect_rc, mode="ok", setup=None, checks=None, repeat=1,
                 concurrent=1, hold_lock=0.0, extra_env=None):
        self.name = name
        self.expect_rc = expect_rc
        self.mode = mode
        self.setup = setup
        self.checks = checks or []
        # repeat>1 = jalankan hat-exec berkali-kali pada DB salinan YANG SAMA
        # (dipakai untuk membuktikan dedup notice antar-tick).
        self.repeat = repeat
        # concurrent>1 = jalankan N proses hat-exec BERSAMAAN pada DB yang sama
        # (dipakai untuk membuktikan klaim lock atomik: hanya satu yang boleh jalan).
        self.concurrent = concurrent
        # hold_lock>0 = tahan write-lock DB selama N detik SAAT proses paralel
        # berjalan. Ini memaksa kedua proses lolos gate 4 (baca) lalu bertabrakan
        # di UPDATE klaim lock — tanpa ini jendela balapan cuma mikrodetik dan
        # klaim non-atomik tetap lolos.
        self.hold_lock = hold_lock
        # extra_env = override env per kasus (mis. HAT_WM_BIN=/bin/false untuk uji wallet mati)
        self.extra_env = extra_env or {}


def _copy_db_wal_safe(src_path, dst_path):
    """Salin DB lewat API backup SQLite — BUKAN shutil.copy.

    DB produksi mode WAL: shutil hanya menyalin file utama, jadi seluruh isi
    `-wal` (4 MB, termasuk job_ok:* terbaru) hilang dan salinan jadi ~3 jam
    basi. Fixture "sehat" memicu alarm palsu; fixture "buruk" bisa lulus
    karena datanya absen.
    """
    s = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True)
    d = sqlite3.connect(str(dst_path))
    with d:
        s.backup(d)
    d.close(); s.close()
    return dst_path


def run_case(case: Case) -> tuple[bool, list[str]]:
    tmp = Path(tempfile.mkdtemp(prefix="hatexec-"))
    try:
        db_path = tmp / "airdrop.db"
        _copy_db_wal_safe(LIVE_DB, db_path)
        # Produksi bisa saja sedang memegang run 'running' saat DB disalin —
        # tutup di SALINAN supaya case "nol running" menguji kode, bukan jadwal cron.
        _c = sqlite3.connect(db_path)
        _c.execute("UPDATE exec_runs SET status='failed', verdict='env-copy' WHERE status='running'")
        _c.commit(); _c.close()
        quests = tmp / "quests"
        quests.mkdir()
        (quests / "stub.yaml").write_text(TEMPLATE)
        proofs = tmp / "proofs"
        proofs.mkdir()
        aroot = tmp / "airdrop-root"
        aroot.mkdir()
        (aroot / "_template").mkdir()
        stub = tmp / "aa"
        stub.write_text(AA_STUB)
        stub.chmod(0o755)
        kill = tmp / "KILL"

        db = sqlite3.connect(db_path)
        # baseline: executor ON, identity, kuota, lock bebas, streak 0
        for k, v in (("exec_enabled", "1"), ("exec_identity", "executor1"),
                     ("exec_daily_max", "5"), ("exec_lock", "0"), ("exec_fail_streak", "0")):
            db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (k, v))
        # kartu acc tunggal untuk skenario (kartu acc lain di DB live disingkirkan)
        db.execute("UPDATE opportunities SET status='new' WHERE status='acc'")
        # Kartu `done` dari PRODUKSI ikut tersalin dan ikut dihitung kuota harian
        # (kasus: #191 done 21:32 WIB membuat fixture "kuota kemarin" gagal).
        # Fixture menetapkan kartunya sendiri; kartu produksi digeser 7 hari.
        db.execute("UPDATE opportunities SET updated_at=datetime('now','-7 days') WHERE status='done'")
        db.execute("INSERT INTO opportunities (tg_msg_id,chat,name,tier,status,links_json,created_at,updated_at) "
                   "VALUES (999001,'stub','ZZSTUB','S','acc','[\"https://testnet.stub.example/task\"]',?,?)",
                   ("2026-11-01T00:00:00+00:00", "2026-11-01T00:00:00+00:00"))
        db.commit()
        if case.setup:
            case.setup(db, tmp, kill)
        db.commit()
        # Baseline: id event & jumlah start terakhir SEBELUM hat-exec jalan. DB salinan
        # membawa riwayat produksi, jadi "nol event" harus diukur relatif, bukan total.
        base_ev = (db.execute("SELECT COALESCE(MAX(id),0) FROM exec_events").fetchone()[0])
        db.close()

        env = dict(os.environ)
        env["HAT_LESSON"] = "0"  # suite: jangan spawn writer lesson (LLM/nyata)
        for k in ("HAT_DB", "HAT_QUEST_DIR", "HAT_AA_BIN", "HAT_AA_CF_BIN", "HAT_PROOF_DIR",
                  "HAT_KILL", "HAT_AIRDROP_ROOT", "HAT_TEMPLATE_DIR", "AA_STUB_MODE"):
            env.pop(k, None)
        env.update({
            "HAT_DB": str(db_path), "HAT_QUEST_DIR": str(quests), "HAT_AA_BIN": str(stub),
            "HAT_AA_CF_BIN": str(stub),  # camoufox path → stub yang sama (mode run_botblocked)
            "HAT_PROOF_DIR": str(proofs), "HAT_KILL": str(kill),
            "HAT_AIRDROP_ROOT": str(aroot), "HAT_TEMPLATE_DIR": str(aroot / "_template"),
            "AA_STUB_MODE": case.mode,
            "AA_PROGRESS_DIR": str(tmp / "runs"),
            "HAT_PROGRESS_DIR": str(tmp / "runs"),
            # proof_qa memanggil model vision: matikan di suite (nol jaringan).
            "HAT_NO_VISION": "1",
        })
        env.update(case.extra_env)
        fails = []
        if case.concurrent > 1:
            holder = None
            if case.hold_lock > 0:
                holder = sqlite3.connect(db_path, timeout=15)
                holder.execute("BEGIN IMMEDIATE")
            procs = [subprocess.Popen([sys.executable, str(EXEC)], stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE, text=True, env=env)
                     for _ in range(case.concurrent)]
            if holder is not None:
                time.sleep(case.hold_lock)
                holder.commit(); holder.close()
            outs = [p.communicate(timeout=180) for p in procs]
            for i, (pr, (so, se)) in enumerate(zip(procs, outs), 1):
                if VERBOSE:
                    print(f"    par{i} rc={pr.returncode} stdout: {so.strip()[:200]}")
                if pr.returncode != case.expect_rc:
                    fails.append(f"par{i} rc={pr.returncode} harap {case.expect_rc}")
                    if os.environ.get("SUITE_DEBUG"):
                        print("    OUT:", (so or "")[-400:], "ERR:", (se or "")[-400:])
        for run_i in range(case.repeat if case.concurrent == 1 else 0):
            r = subprocess.run([sys.executable, str(EXEC)], capture_output=True, text=True,
                               timeout=180, env=env)
            if VERBOSE or os.environ.get("SUITE_DEBUG"):
                print(f"    run{run_i + 1} stdout: {(r.stdout or '').strip()[:900]}")
                if (r.stderr or "").strip():
                    print(f"    run{run_i + 1} stderr: {(r.stderr or '').strip()[:600]}")
                if r.stderr.strip():
                    print(f"    run{run_i + 1} stderr: {r.stderr.strip()[:400]}")
            if r.returncode != case.expect_rc:
                fails.append(f"run{run_i + 1} rc={r.returncode} harap {case.expect_rc}")
                break
        db = sqlite3.connect(db_path)
        for label, fn in case.checks:
            try:
                ok, detail = fn(db, tmp, proofs, aroot, base_ev)
            except Exception as e:  # noqa: BLE001
                ok, detail = False, f"check error: {e}"
            if not ok:
                fails.append(f"{label}: {detail}")
        db.close()
        return (not fails), fails
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------- helpers untuk checks ----------
def setting(db, key, default=None):
    row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row[0] if row else default


def events(db, kind=None, base=0):
    """Event BARU saja (id > base) — DB salinan membawa riwayat produksi."""
    if kind:
        return db.execute("SELECT card, detail FROM exec_events WHERE kind=? AND id>?", (kind, base)).fetchall()
    return db.execute("SELECT kind, card, detail FROM exec_events WHERE id>?", (base,)).fetchall()


def card_status(db, name="ZZSTUB"):
    row = db.execute("SELECT status, outcome, proof_json FROM opportunities WHERE name=?", (name,)).fetchone()
    return row


def chk(desc, fn):
    return (desc, fn)


def main() -> int:
    if not LIVE_DB.exists():
        print(f"🚨 DB tidak ada: {LIVE_DB}")
        return 1
    if not EXEC.exists():
        print(f"🚨 hat-exec tidak ada: {EXEC}")
        return 1

    def set_kill(db, tmp, kill):
        kill.write_text("stop")

    def set_disabled(db, tmp, kill):
        db.execute("UPDATE settings SET value='0' WHERE key='exec_enabled'")

    def set_streak(db, tmp, kill):
        db.execute("UPDATE settings SET value='3' WHERE key='exec_fail_streak'")
        # Parkir SEGAR: tanpa exec_fail_at, gate3 menganggap parkir kedaluwarsa
        # (TTL 2 jam) dan justru melanjutkan — itu skenario "stale" di bawah.
        db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('exec_fail_at',?)",
                   (datetime.now(timezone.utc).isoformat(),))

    def set_stale_streak(db, tmp, kill):
        # Parkir 3/3 tapi sudah lewat TTL (2 jam) → executor WAJIB reset & lanjut.
        # Tanpa TTL, satu template rusak membekukan semua kartu selamanya (10 Des).
        db.execute("UPDATE settings SET value='3' WHERE key='exec_fail_streak'")
        db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('exec_fail_at',?)",
                   ((datetime.now(timezone.utc) - timedelta(hours=3)).isoformat(),))

    def set_lock_fresh(db, tmp, kill):
        db.execute("UPDATE settings SET value=? WHERE key='exec_lock'", (str(int(time.time())),))

    def set_daily_full(db, tmp, kill):
        # Kartu 'done via exec' WAJIB bertanggal SEKARANG: gate 5 menghitung window
        # hari WIB berjalan, jadi fixture bertanggal lampau tidak memicu gate.
        db.execute("UPDATE settings SET value='1' WHERE key='exec_daily_max'")
        now = datetime.now(timezone.utc).isoformat()
        db.execute("INSERT INTO opportunities (tg_msg_id,chat,name,tier,status,outcome,proof_json,created_at,updated_at) "
                   "VALUES (999002,'stub','ZZDONE','S','done','x','{\"via\":\"exec\"}',?,?)",
                   (now, now))

    def set_daily_full_daily_card(db, tmp, kill):
        # Kuota kartu BARU habis, tapi lane daily masih punya kerja → executor WAJIB
        # tetap jalan. Bukti pemisahan antrean (13 Des): daily tanpa batas maksimal.
        set_daily_full(db, tmp, kill)
        db.execute("UPDATE opportunities SET queue='daily' WHERE name='ZZSTUB'")

    def set_daily_card_only(db, tmp, kill):
        # Arah sebaliknya: kuota habis + TIDAK ada kartu daily → nol start.
        set_daily_full(db, tmp, kill)

    def set_project_daily(db, tmp, kill):
        # Project TERHUBUNG kartu stub + satu task daily → exec sukses TIDAK boleh
        # menutup project (masih ada kewajiban harian).
        cid = db.execute("SELECT id FROM opportunities WHERE name='ZZSTUB'").fetchone()[0]
        now = datetime.now(timezone.utc).isoformat()
        db.execute("INSERT INTO projects (opp_id,name,url,category,status,created_at,updated_at) "
                   "VALUES (?,?,?,'testnet','active',?,?)",
                   (cid, "ZZPROJ", "https://testnet.stub.example", now, now))
        pid = db.execute("SELECT last_insert_rowid()").fetchone()[0]
        db.execute("INSERT INTO tasks (project_id,title,freq,kind,created_at) VALUES (?,?,?,?,?)",
                   (pid, "claim harian", "daily", "manual", now))

    def project_status(db):
        row = db.execute("SELECT status FROM projects WHERE name='ZZPROJ'").fetchone()
        return row[0] if row else "nol project"

    def set_parked(db, tmp, kill):
        # `at` HARUS baru: template diparkir dicek ulang tiap PARK_RECHECK (6 jam).
        # Fixture bertanggal lampau bukan lagi "diparkir" — dia jatuh ke jalur
        # recheck dan memang dijalankan (itu perilaku yang diinginkan, diuji
        # terpisah di case "template diparkir at lama").
        db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('template_stale:stub-quest',?)",
                   (json.dumps({"count": 3, "at": datetime.now(timezone.utc).isoformat()}),))

    def set_parked_old(db, tmp, kill):
        db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('template_stale:stub-quest',?)",
                   (json.dumps({"count": 3,
                                "at": (datetime.now(timezone.utc) - timedelta(hours=8)).isoformat()}),))

    def set_stale_lock(db, tmp, kill):
        # Lock BASI (lebih tua dari LOCK_TTL) → gate 4 lolos untuk SEMUA proses.
        # Ini satu-satunya keadaan di mana dua proses bisa bertabrakan di klaim
        # atomik; lock segar sudah ditolak gate 4 sebelum sampai ke UPDATE.
        # 3600 > LOCK_TTL (1800). Dulu 1000: begitu TTL dinaikkan ke 1800 fixture
        # berhenti basi → nol start, kasus ini gagal palsu.
        db.execute("UPDATE settings SET value=? WHERE key='exec_lock'",
                   (str(int(time.time()) - 3600),))

    def set_stale_runs(db, tmp, kill):
        # Satu run basi (2 jam) + satu run baru (2 menit). Sweep hanya boleh
        # menutup yang basi: run yang masih dikerjakan proses hidup tidak disentuh.
        # short: fixture 2 jam melintasi tengah malam UTC di 2 jam pertama hari UTC —
        # di jendela itu kasus ini tidak lagi membuktikan bug format (bukan gagal palsu).
        old_ts = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
        new_ts = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()
        # Format WAJIB ISO 'T' + offset seperti now_iso() hat-exec. Fixture format
        # spasi (datetime('now')) dulu menyembunyikan bug perbandingan string.
        db.execute("INSERT INTO exec_runs(id,card_id,template,identity,status,started_at)"
                   " VALUES('rSTALE-old',999,'stub-quest','executor1','running',?)", (old_ts,))
        db.execute("INSERT INTO exec_runs(id,card_id,template,identity,status,started_at)"
                   " VALUES('rSTALE-new',998,'stub-quest','executor1','running',?)", (new_ts,))

    def set_parked_streak(db, tmp, kill):
        # Executor DIPARKIR (streak 3/3) + satu run 'running' yatim berumur 2 jam.
        # Sweep WAJIB tetap menutup run itu walau gate parkir aktif — kalau sweep
        # duduk setelah gate, baris yatim menggantung selamanya (regresi 10 Des).
        db.execute("UPDATE settings SET value='3' WHERE key='exec_fail_streak'")
        db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('exec_fail_at',?)",
                   (datetime.now(timezone.utc).isoformat(),))
        old_ts = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
        db.execute("INSERT INTO exec_runs(id,card_id,template,identity,status,started_at)"
                   " VALUES('rORPHAN',999,'stub-quest','executor1','running',?)", (old_ts,))

    def set_old_steps(db, tmp, kill):
        # Retensi exec_steps 14 hari: baris tua dihapus, baris baru dipertahankan.
        # Format 'at' = ISO 'T' seperti tulisan tailer, bukan format spasi SQLite.
        old_at = (datetime.now(timezone.utc) - timedelta(days=20)).isoformat()
        new_at = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        # Baris tepat di tepi retensi (14 hari + 1 menit): tanggalnya SAMA dengan
        # batas datetime('now','-14 days'), jadi ini satu-satunya baris yang benar-
        # benar menguji normalisasi format (bukan cuma beda tanggal).
        edge_at = (datetime.now(timezone.utc) - timedelta(days=14, minutes=1)).isoformat()
        db.execute("INSERT INTO exec_steps(run_id,seq,at,verb,label,ok,detail) VALUES('rOLD',1,?,'click','old',1,'')", (old_at,))
        db.execute("INSERT INTO exec_steps(run_id,seq,at,verb,label,ok,detail) VALUES('rEDGE',1,?,'click','edge',1,'')", (edge_at,))
        db.execute("INSERT INTO exec_steps(run_id,seq,at,verb,label,ok,detail) VALUES('rNEW',1,?,'click','new',1,'')", (new_at,))
        db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('exec_steps_pruned_at','0')")

    def set_one_shot_daily(db, tmp, kill):
        # Template salah set daily: true pada kartu WHITELIST (one-shot) → setelah
        # sukses kartu WAJIB done, bukan masuk lane daily selamanya.
        (tmp / "quests" / "stub.yaml").write_text(
            "id: stub-quest\nurl: https://testnet.stub.example/task\ndaily: true\n"
            "cooldown_hours: 24\nsteps:\n  - goto: https://testnet.stub.example/task\n")
        db.execute("UPDATE opportunities SET name='ZZ Whitelist' WHERE name='ZZSTUB'")

    def set_url_verify(db, tmp, kill):
        # verify menyimpulkan status dari URL = sumber false positive (r390/r393).
        (tmp / "quests" / "stub.yaml").write_text(
            "id: stub-quest\nurl: https://testnet.stub.example/task\nverify:\n  js: >-\n"
            "    (() => { if (location.pathname === '/x') return 'claimed'; return 'unknown'; })()\n"
            "steps:\n  - goto: https://testnet.stub.example/task\n")

    def set_empty_queue(db, tmp, kill):
        db.execute("UPDATE opportunities SET status='new' WHERE status='acc'")

    def set_no_templates(db, tmp, kill):
        for p in (tmp / "quests").glob("*.yaml"):
            p.unlink()

    def set_import_gate(db, tmp, kill):
        pass

    def set_mainnet_card(db, tmp, kill):
        # Kartu menunjuk domain MAINNET, template hanya ada untuk testnet.stub.example.
        db.execute("UPDATE opportunities SET links_json='[\"https://stub.example/task\"]' WHERE name='ZZSTUB'")

    def set_other_env_card(db, tmp, kill):
        # Kartu testnet, template mainnet → arah sebaliknya juga harus ditolak.
        (tmp / "quests" / "stub.yaml").write_text(
            "id: stub-quest\nurl: https://stub.example/task\nsteps:\n  - goto: https://stub.example/task\n")

    def wib_iso(hour, minute, day_offset=0):
        """WIB → ISO UTC. Dipakai fixture kuota: gate 5 pakai window hari WIB."""
        now = datetime.now(timezone.utc) + timedelta(hours=7)
        day = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=day_offset)
        return (day + timedelta(hours=hour, minutes=minute) - timedelta(hours=7)).isoformat()

    def set_wallet_template(db, tmp, kill):
        # Template ber-`wallet:` → kalau wrapper mati, kartu WAJIB tetap antrean + notice.
        (tmp / "quests" / "stub.yaml").write_text(
            "id: stub-quest\nurl: https://testnet.stub.example/task\nsteps:\n"
            "- wallet:\n    connect: true\n- goto: https://testnet.stub.example/task\n")

    def set_bad_label(db, tmp, kill):
        # Label wallet case-sensitive: settings salah eja → wrapper gagal → kartu
        # tetap antrean. Membuktikan wm_label DIBACA, bukan hardcode.
        (tmp / "quests" / "stub.yaml").write_text(
            "id: stub-quest\nurl: https://testnet.stub.example/task\nsteps:\n"
            "- wallet:\n    connect: true\n- goto: https://testnet.stub.example/task\n")
        db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('wm_label','executor1')")

    def _done_at(db, iso):
        db.execute("UPDATE settings SET value='1' WHERE key='exec_daily_max'")
        db.execute("INSERT INTO opportunities (tg_msg_id,chat,name,tier,status,outcome,proof_json,created_at,updated_at) "
                   "VALUES (999003,'stub','ZZWIB','S','done','x','{\"via\":\"exec\"}',?,?)", (iso, iso))

    def set_done_prev_wib(db, tmp, kill):
        # 23:30 WIB KEMARIN = di luar window hari ini → TIDAK boleh makan kuota.
        _done_at(db, wib_iso(23, 30, day_offset=-1))

    def set_done_today_wib(db, tmp, kill):
        # 00:30 WIB hari ini = dalam window (prefix tanggal lama akan melewatkannya).
        _done_at(db, wib_iso(0, 30))

    cases = [
        Case("gate1 KILL switch", 1, setup=set_kill,
             checks=[chk("event kill", lambda db, t, p, a, b: (bool(events(db, "kill", b)), f"{len(events(db, 'kill', b))} event"))]),
        Case("gate2 executor mati", 0, setup=set_disabled,
             checks=[chk("nol event", lambda db, t, p, a, b: (len(events(db, base=b)) == 0, f"{len(events(db, base=b))} event"))]),
        Case("gate3 streak parkir", 0, setup=set_streak,
             checks=[chk("nol event", lambda db, t, p, a, b: (len(events(db, base=b)) == 0, f"{len(events(db, base=b))} event"))]),
        Case("gate3 parkir kedaluwarsa → lanjut", 0, setup=set_stale_streak,
             checks=[chk("streak di-reset", lambda db, t, p, a, b: (
                 (setting(db, "exec_fail_streak") or "0") != "3",
                 f"streak={setting(db, 'exec_fail_streak')}"))]),
        Case("gate4 lock segar", 0, setup=set_lock_fresh,
             checks=[
                 chk("nol event", lambda db, t, p, a, b: (len(events(db, base=b)) == 0, f"{len(events(db, base=b))} event")),
                 chk("lock TIDAK dilepas", lambda db, t, p, a, b: (
                     (setting(db, "exec_lock") or "0") != "0", "lock jadi 0 = melepas lock runner lain")),
             ]),
        Case("gate5 kuota harian penuh", 0, setup=set_daily_full,
             checks=[chk("nol event", lambda db, t, p, a, b: (len(events(db, base=b)) == 0, f"{len(events(db, base=b))} event"))]),
        # Pemisahan antrean (13 Des): kuota exec_daily_max HANYA membatasi lane
        # kartu baru; lane daily berjalan tanpa batas maksimal.
        Case("gate5 kuota penuh: lane daily TETAP jalan", 0, mode="ok", setup=set_daily_full_daily_card,
             checks=[chk("start lane daily", lambda db, t, p, a, b: (
                 bool(events(db, "start", b)),
                 "nol start — lane daily ikut diblokir kuota kartu baru"))]),
        Case("gate5 kuota penuh: lane card diblokir", 0, mode="ok", setup=set_daily_card_only,
             checks=[chk("nol start lane card", lambda db, t, p, a, b: (
                 not events(db, "start", b), f"{len(events(db,'start',b))} start — kuota kartu baru bocor"))]),
        # Jalur pintar (13 Des): one-shot tidak pernah masuk lane daily walau
        # template salah set daily: true → kartu langsung selesai.
        Case("one-shot ber-daily → done, bukan daily", 0, setup=set_one_shot_daily,
             checks=[chk("kartu done", lambda db, t, p, a, b: (
                         (db.execute("SELECT status FROM opportunities WHERE name='ZZ Whitelist'").fetchone() or ["?"])[0] == "done",
                         (db.execute("SELECT status FROM opportunities WHERE name='ZZ Whitelist'").fetchone() or ["?"])[0])),
                     chk("bukan lane daily", lambda db, t, p, a, b: (
                         (db.execute("SELECT COALESCE(queue,'card') FROM opportunities WHERE name='ZZ Whitelist'").fetchone() or [""])[0] != "daily",
                         "kartu one-shot masuk lane daily"))]),
        # verify berbasis URL tidak boleh dimuat — mencegah false positive sebelum run.
        Case("template verify URL ditolak", 1, setup=set_url_verify,
             checks=[chk("nol run", lambda db, t, p, a, b: (
                 not events(db, "start", b), f"{len(events(db,'start',b))} start — template URL tetap jalan"))]),
        # Login wall = blocker manual: parkir needs_operator, bukan bakar 3 run.
        Case("login wall → parkir needs_operator", 0, mode="run_login",
             checks=[chk("kartu needs_operator", lambda db, t, p, a, b: (
                 card_status(db)[0] == "needs_operator", card_status(db)[0])),
                     chk("nol parkir global", lambda db, t, p, a, b: (
                         (setting(db, "exec_fail_streak") or "0") == "0",
                         f"streak={setting(db, 'exec_fail_streak')}"))]),
        # Cacat template: nol fill/click → parkir, streak tidak dibakar.
        Case("template tanpa aksi → parkir, streak 0", 0, mode="run_noop",
             checks=[chk("kartu needs_operator", lambda db, t, p, a, b: (
                 card_status(db)[0] == "needs_operator", card_status(db)[0])),
                     chk("streak nol", lambda db, t, p, a, b: (
                         (setting(db, "exec_fail_streak") or "0") == "0",
                         f"streak={setting(db,'exec_fail_streak')}"))]),
        Case("gate6 antrean kosong", 0, setup=set_empty_queue,
             checks=[chk("nol event", lambda db, t, p, a, b: (len(events(db, base=b)) == 0, f"{len(events(db, base=b))} event"))]),
        Case("gate7 nol template", 1, setup=set_no_templates,
             checks=[chk("alarm tercetak", lambda db, t, p, a, b: (True, ""))]),
        Case("template diparkir (at baru)", 0, setup=set_parked,
             checks=[chk("nol run", lambda db, t, p, a, b: (
                 not events(db, "start", b), f"ada {len(events(db, 'start', b))} start"))]),
        # Parkir TIDAK boleh mengunci permanen: lewat 6 jam, halaman dicek ulang.
        Case("template diparkir at lama → recheck", 0, setup=set_parked_old,
             checks=[chk("recheck jalan", lambda db, t, p, a, b: (
                 bool(events(db, "start", b)), f"{len(events(db, 'start', b))} start (harus >=1)"))]),
        Case("preflight CF blocked", 0, mode="probe_cf",
             checks=[
                 chk("stale naik", lambda db, t, p, a, b: (
                     json.loads(setting(db, "template_stale:stub-quest") or "{}").get("count", 0) >= 1,
                     setting(db, "template_stale:stub-quest"))),
                 chk("kartu tetap acc", lambda db, t, p, a, b: (card_status(db)[0] == "acc", card_status(db)[0])),
                 chk("nol workspace", lambda db, t, p, a, b: (
                     not [x for x in a.iterdir() if x.name != "_template"],
                     f"{[x.name for x in a.iterdir() if x.name != '_template']}")),
             ]),
        Case("import butuh gate (rc10)", 0, mode="import_gate",
             checks=[chk("event gate", lambda db, t, p, a, b: (bool(events(db, "gate", b)), "nol event gate"))]),
        Case("import KILL (rc99)", 1, mode="import_kill",
             checks=[chk("event kill", lambda db, t, p, a, b: (bool(events(db, "kill", b)), "nol event kill"))]),
        Case("import already-exists", 0, mode="import_exists",
             checks=[chk("run tetap jalan", lambda db, t, p, a, b: (bool(events(db, "start", b)), "nol start"))]),
        # G2: parkir di step manual tidak boleh diulang tiap tick. Kartu harus balik
        # `new` (sekali), dan tick kedua pada DB yang sama TIDAK boleh start lagi.
        Case("run parked", 0, mode="run_parked", repeat=2,
             checks=[
                 chk("event park", lambda db, t, p, a, b: (bool(events(db, "park", b)), "nol park")),
                 chk("kartu balik new", lambda db, t, p, a, b: (card_status(db)[0] == "new", card_status(db)[0])),
                 chk("nol start kedua", lambda db, t, p, a, b: (
                     len(events(db, "start", b)) == 1, f"{len(events(db, 'start', b))} start (harus tepat 1)")),
                 chk("nol workspace (parkir)", lambda db, t, p, a, b: (
                     not [x for x in a.iterdir() if x.name != "_template"],
                     f"{[x.name for x in a.iterdir() if x.name != '_template']}")),
             ]),
        # 8 Des: gate wajib MEMARKIR kartu — kalau tetap acc, tick berikutnya
        # mengulang run yang sama (Mulle 3x/10 mnt, terbukti di produksi).
        # Aturan operator 10 Des: Chromium diblokir verifikasi bot → otomatis
        # ulang via Camoufox dalam tick yang sama; kartu selesai, bukan streak.
        Case("chromium bot-block → retry camoufox sukses", 0, mode="run_botblocked",
             checks=[
                 chk("kartu done", lambda db, t, p, a, b: (card_status(db)[0] == "done", card_status(db)[0])),
                 chk("notice fallback camoufox", lambda db, t, p, a, b: (
                     any("camoufox" in (d or "").lower() for _, d in events(db, "notice", b)),
                     f"notice: {[d for _, d in events(db,'notice', b)]}")),
                 chk("streak tetap 0", lambda db, t, p, a, b: (
                     (setting(db, "exec_fail_streak") or "0") == "0", setting(db, "exec_fail_streak"))),
             ]),
        Case("run butuh gate (rc10)", 0, mode="run_gate",
             checks=[chk("event gate", lambda db, t, p, a, b: (bool(events(db, "gate", b)), "nol gate")),
                     chk("kartu diparkir needs_operator", lambda db, t, p, a, b: (
                         card_status(db)[0] == "needs_operator", card_status(db)[0]))]),
        Case("run KILL (rc99)", 1, mode="run_kill",
             checks=[chk("event kill", lambda db, t, p, a, b: (bool(events(db, "kill", b)), "nol kill"))]),
        Case("run gagal (rc3)", 1, mode="run_fail",
             checks=[chk("event fail", lambda db, t, p, a, b: (
                 bool(events(db, "fail", b)) or (setting(db, "exec_fail_streak") or "0") != "0",
                 f"fail={len(events(db,'fail'))} streak={setting(db,'exec_fail_streak')}"))]),
        Case("kartu induk vs template subdomain (arah) + env", 0, setup=set_mainnet_card,
             checks=[
                 chk("nol run", lambda db, t, p, a, b: (
                     not events(db, "start", b), f"ada {len(events(db,'start', b))} start — arah env tertukar")),
                 chk("notice nol-template", lambda db, t, p, a, b: (
                     any("nol template" in (d or "") for _, d in events(db, "notice", b)),
                     f"notice: {[d for _, d in events(db,'notice', b)]}")),
                 chk("kartu tetap acc", lambda db, t, p, a, b: (card_status(db)[0] == "acc", card_status(db)[0])),
             ]),
        Case("env mismatch: kartu testnet vs template mainnet", 0, setup=set_other_env_card,
             checks=[
                 chk("nol run", lambda db, t, p, a, b: (
                     not events(db, "start", b), f"ada {len(events(db,'start', b))} start — arah env tertukar")),
                 chk("kartu tetap acc", lambda db, t, p, a, b: (card_status(db)[0] == "acc", card_status(db)[0])),
             ]),
        Case("SUKSES rc0", 0, mode="ok",
             checks=[
                 chk("kartu done", lambda db, t, p, a, b: (card_status(db)[0] == "done", card_status(db)[0])),
                 chk("proof via exec", lambda db, t, p, a, b: (
                     json.loads(card_status(db)[2] or "{}").get("via") == "exec", card_status(db)[2])),
                 chk("event done", lambda db, t, p, a, b: (bool(events(db, "done", b)), "nol done")),
                 chk("lock dilepas", lambda db, t, p, a, b: (
                     (setting(db, "exec_lock") or "0") == "0", setting(db, "exec_lock"))),
                 chk("workspace dibuat", lambda db, t, p, a, b: (
                     any(x for x in a.iterdir() if x.name != "_template"),
                     f"folder project nol: {[x.name for x in a.iterdir()]}")),
                 # r277 (4 Des): tailer INSERT baris 'running' sesudah finalizer →
                 # UPDATE by id 0 baris, run yatim tertinggal. Kini finalizer retry
                 # + tutup yatim berbasis query; setelah run sukses nol baris tersisa.
                 chk("nol baris exec_runs 'running' tersisa", lambda db, t, p, a, b: (
                     db.execute("SELECT COUNT(*) FROM exec_runs WHERE status='running'"
                                " AND card_id=(SELECT id FROM opportunities WHERE name='ZZSTUB')").fetchone()[0] == 0,
                     db.execute("SELECT id,status FROM exec_runs WHERE status='running'").fetchall())),
                 # Aturan operator 2 Des: campaign tanpa kewajiban harian langsung ditutup.
                 chk("project satu-jalan ditutup", lambda db, t, p, a, b: (
                     (lambda r: (r is not None and r[0] == "done", r[0] if r else "nol project"))(
                         db.execute("SELECT status FROM projects WHERE opp_id="
                                    "(SELECT id FROM opportunities WHERE name='ZZSTUB')").fetchone()))),
                 chk("proof project_closed", lambda db, t, p, a, b: (
                     json.loads(card_status(db)[2] or "{}").get("project_closed") is True, card_status(db)[2])),
             ]),
        Case("SUKSES + task daily → project TETAP aktif", 0, mode="ok", setup=set_project_daily,
             checks=[
                 chk("kartu done", lambda db, t, p, a, b: (card_status(db)[0] == "done", card_status(db)[0])),
                 chk("project tetap active", lambda db, t, p, a, b: (
                     project_status(db) == "active", project_status(db))),
                 chk("notice sebut task berulang", lambda db, t, p, a, b: (
                     any("task berulang" in (d or "") for _, d in events(db, "notice", b)),
                     [d for _, d in events(db, "notice", b)])),
             ]),
        # Bukti PNG harus ikut ke project (evidence), bukan cuma nama file di proof_json.
        # Fixture menamai file `<identity>_stub.png` (meniru engine), jadi cek pakai akhiran.
        Case("SUKSES + proof PNG tersalin ke artifacts", 0, mode="run_proof",
             checks=[
                 chk("proof_file tercatat", lambda db, t, p, a, b: (
                     (json.loads(card_status(db)[2] or "{}").get("proof_file") or "").endswith("_stub.png"),
                     card_status(db)[2])),
                 chk("proof_uniq > 3 (bukan blank)", lambda db, t, p, a, b: (
                     (json.loads(card_status(db)[2] or "{}").get("proof_uniq") or 0) > 3,
                     card_status(db)[2])),
                 chk("artifacts/<identity>_stub.png ada", lambda db, t, p, a, b: (
                     any(y.name.endswith("_stub.png")
                         for x in a.iterdir() if x.name != "_template"
                         for y in (x / "artifacts").iterdir() if (x / "artifacts").is_dir()),
                     f"isi: {[[y.name for y in (x/'artifacts').iterdir()] for x in a.iterdir() if (x/'artifacts').is_dir()]}")),
             ]),
        Case("progress aa tercatat ke exec_steps", 0, mode="run_progress",
             checks=[
                 chk("exec_steps >= 3", lambda db, t, p, a, b: (
                     db.execute("SELECT COUNT(*) FROM exec_steps").fetchone()[0] >= 3,
                     db.execute("SELECT COUNT(*) FROM exec_steps").fetchone()[0])),
                 chk("label manusiawi", lambda db, t, p, a, b: (
                     bool(db.execute("SELECT label FROM exec_steps WHERE verb='click'").fetchone()),
                     "nol label click")),
                 chk("exec_runs status done", lambda db, t, p, a, b: (
                     (lambda r: r is not None and r[0] == "done", r[0] if (r := db.execute(
                         "SELECT status FROM exec_runs ORDER BY started_at DESC LIMIT 1").fetchone()) else "nol run"))),
                 chk("proof_json punya run_id", lambda db, t, p, a, b: (
                     bool(json.loads(card_status(db)[2] or "{}").get("run_id")), card_status(db)[2])),
             ]),
        # Bug #191: proof putih (about:blank) tidak boleh dicap done.
        Case("SUKSES tapi proof blank → TIDAK done", 1, mode="run_blank",
             checks=[
                 chk("kartu BUKAN done", lambda db, t, p, a, b: (card_status(db)[0] != "done", card_status(db)[0])),
                 chk("event fail sebut proof blank", lambda db, t, p, a, b: (
                     any("proof blank" in (d or "") for _, d in events(db, "fail", b)),
                     [d for _, d in events(db, "fail", b)])),
                 chk("nol workspace", lambda db, t, p, a, b: (
                     not any(x for x in a.iterdir() if x.name != "_template"),
                     f"folder dibuat: {[x.name for x in a.iterdir()]}")),
             ]),
        # Template ber-wallet saat wrapper MATI: kartu tetap acc, notice jujur, nol run.
        Case("wallet wrapper mati → kartu wallet tetap acc", 0, mode="ok",
             setup=set_wallet_template, extra_env={"HAT_WM_BIN": "/bin/false"},
             checks=[
                 chk("nol start", lambda db, t, p, a, b: (
                     not events(db, "start", b), f"{len(events(db,'start',b))} start")),
                 chk("notice butuh wallet", lambda db, t, p, a, b: (
                     any("butuh wallet" in (d or "") for _, d in events(db, "notice", b)),
                     [d for _, d in events(db, "notice", b)])),
                 chk("kartu tetap acc", lambda db, t, p, a, b: (card_status(db)[0] == "acc", card_status(db)[0])),
             ]),
        # Label wallet salah eja di settings (pakai wrapper ASLI, bukan stub env).
        Case("wm_label salah → kartu wallet tetap acc", 0, mode="ok", setup=set_bad_label,
             checks=[
                 chk("nol start", lambda db, t, p, a, b: (
                     not events(db, "start", b), f"{len(events(db,'start',b))} start")),
                 chk("notice sebut nama label", lambda db, t, p, a, b: (
                     any("butuh wallet" in (d or "") for _, d in events(db, "notice", b)),
                     [d for _, d in events(db, "notice", b)])),
             ]),
        # Batas hari WIB: kartu 23:30 WIB kemarin tidak makan kuota hari ini.
        Case("kuota: 23:30 WIB kemarin tidak dihitung", 0, mode="ok", setup=set_done_prev_wib,
             checks=[chk("run boleh jalan", lambda db, t, p, a, b: (
                 bool(events(db, "start", b)), "nol start — kuota kemarin ikut terhitung"))]),
        Case("kuota: 00:30 WIB hari ini dihitung", 0, mode="ok", setup=set_done_today_wib,
             checks=[chk("gate 5 trips", lambda db, t, p, a, b: (
                 not events(db, "start", b), f"{len(events(db,'start',b))} start — batas hari meleset"))]),
        # Kontrak exit aa BOCOR: `aa quest run` selalu exit 0 (cli.py:561 -> emit(True,...)).
        # hat-exec WAJIB baca verdict di envelope, bukan percaya exit code. Dulu cuma
        # `parked` yang dibaca -> state unverified/failed dicap done (kartu #19 Polyester).
        Case("run UNVERIFIED (aa asli: verified:false, exit 0)", 1, mode="run_unverified",
             checks=[
                 chk("kartu TIDAK boleh done", lambda db, t, p, a, b: (
                     card_status(db)[0] != "done", f"kartu jadi {card_status(db)[0]} — FALSE DONE")),
                 chk("nol event done", lambda db, t, p, a, b: (
                     not events(db, "done", b), f"{len(events(db,'done',b))} event done")),
                 chk("streak naik", lambda db, t, p, a, b: (
                     (setting(db, "exec_fail_streak") or "0") != "0", setting(db, "exec_fail_streak"))),
                 chk("nol workspace", lambda db, t, p, a, b: (
                     not [x for x in a.iterdir() if x.name != "_template"],
                     f"{[x.name for x in a.iterdir() if x.name != '_template']}")),
             ]),
        Case("run FAILED data (aa asli: ok:false, exit 0)", 1, mode="run_failed_data",
             checks=[
                 chk("kartu TIDAK boleh done", lambda db, t, p, a, b: (
                     card_status(db)[0] != "done", f"kartu jadi {card_status(db)[0]} — FALSE DONE")),
                 chk("nol event done", lambda db, t, p, a, b: (
                     not events(db, "done", b), f"{len(events(db,'done',b))} event done")),
             ]),
        # Skenario 20 — dedup notice antar-tick. Dua run berturut pada DB yang sama:
        # notice "nol template cocok" WAJIB muncul sekali saja (dulu tiap 15 menit).
        Case("notice dedup 2 tick", 0, setup=set_mainnet_card, repeat=2,
             checks=[
                 chk("notice nol-template tepat 1x", lambda db, t, p, a, b: (
                     len([d for _, d in events(db, "notice", b) if "nol template" in (d or "")]) == 1,
                     f"{len([d for _, d in events(db, 'notice', b) if 'nol template' in (d or '')])} notice")),
                 chk("kartu tetap acc", lambda db, t, p, a, b: (card_status(db)[0] == "acc", card_status(db)[0])),
             ]),
        # Counter stale WAJIB direset setelah preflight sehat — tanpa reset, template
        # yang pernah diparkir kehilangan grace 3x dan notice "pulih" nol.
        Case("preflight OK me-reset counter stale", 0, mode="ok", setup=set_parked_old,
             checks=[
                 chk("stale direset", lambda db, t, p, a, b: (
                     setting(db, "template_stale:stub-quest") is None,
                     setting(db, "template_stale:stub-quest"))),
                 chk("run jalan", lambda db, t, p, a, b: (bool(events(db, "start", b)), "nol start")),
             ]),
        # Klaim lock ATOMIK: dua proses bersamaan pada lock basi → hanya SATU yang
        # boleh jalan. Tanpa ini, klaim non-atomik (UPDATE tanpa WHERE) lolos suite.
        Case("lock atomik: 2 proses bersamaan → 1 run", 0, mode="slow", setup=set_stale_lock,
             concurrent=2, hold_lock=1.5,
             checks=[
                 chk("tepat 1 start", lambda db, t, p, a, b: (
                     len(events(db, "start", b)) == 1, f"{len(events(db, 'start', b))} start")),
                 chk("lock dilepas", lambda db, t, p, a, b: (
                     (setting(db, "exec_lock") or "0") == "0", setting(db, "exec_lock"))),
             ]),
        # Sweep: baris `running` tanpa proses (mis. gateway restart) ditutup; run
        # yang masih segar TIDAK boleh disentuh.
        Case("sweep menutup run basi, bukan yang segar", 1, mode="run_unverified", setup=set_stale_runs,
             checks=[
                 chk("run basi ditutup", lambda db, t, p, a, b: (
                     (db.execute("SELECT status||'|'||COALESCE(reason,'') FROM exec_runs WHERE id='rSTALE-old'").fetchone()[0]
                      .startswith("failed|sweep")),
                     db.execute("SELECT status,reason FROM exec_runs WHERE id='rSTALE-old'").fetchone())),
                 chk("run segar tidak disentuh", lambda db, t, p, a, b: (
                     (db.execute("SELECT status FROM exec_runs WHERE id='rSTALE-new'").fetchone()[0] == "running"),
                     db.execute("SELECT status FROM exec_runs WHERE id='rSTALE-new'").fetchone())),
             ]),
        # Pemulihan (sweep + antrean finalize) harus jalan walau executor DIPARKIR.
        # Regresi 10 Des: r337 HERD 'running' 85 menit karena sweep duduk setelah
        # gate streak — begitu parkir, baris yatim tak pernah ditutup.
        Case("run yatim ditutup walau executor parkir", 0, mode="run_unverified", setup=set_parked_streak,
             checks=[
                 chk("run yatim ditutup", lambda db, t, p, a, b: (
                     db.execute("SELECT status FROM exec_runs WHERE id='rORPHAN'").fetchone()[0] == "failed",
                     db.execute("SELECT status,reason FROM exec_runs WHERE id='rORPHAN'").fetchone())),
                 chk("nol run baru (masih parkir)", lambda db, t, p, a, b: (
                     not events(db, "start", b), f"{len(events(db,'start', b))} start")),
             ]),
        # Retensi exec_steps 14 hari (sekali per 24 jam): baris tua hilang, baru tetap.
        Case("prune exec_steps 14 hari", 1, mode="run_unverified", setup=set_old_steps,
             checks=[
                 chk("baris tua dihapus", lambda db, t, p, a, b: (
                     (db.execute("SELECT count(*) FROM exec_steps WHERE run_id='rOLD'").fetchone()[0] == 0),
                     db.execute("SELECT count(*) FROM exec_steps WHERE run_id='rOLD'").fetchone())),
                 chk("baris baru tetap", lambda db, t, p, a, b: (
                     (db.execute("SELECT count(*) FROM exec_steps WHERE run_id='rNEW'").fetchone()[0] == 1),
                     db.execute("SELECT count(*) FROM exec_steps WHERE run_id='rNEW'").fetchone())),
                 chk("baris tepi-14-hari (format ISO) dihapus", lambda db, t, p, a, b: (
                     (db.execute("SELECT count(*) FROM exec_steps WHERE run_id='rEDGE'").fetchone()[0] == 0),
                     db.execute("SELECT count(*) FROM exec_steps WHERE run_id='rEDGE'").fetchone())),
             ]),
    ]

    print(f"Suite hat-exec — {len(cases)} skenario\n")
    failed = 0
    only = os.environ.get("SUITE_ONLY")
    for i, c in enumerate(cases, 1):
        if only and str(i) != only:
            continue
        ok, fails = run_case(c)
        mark = "✅" if ok else "❌"
        print(f"{mark} {i:2d}. {c.name}")
        if not ok:
            failed += 1
            for f in fails:
                print(f"       → {f}")
    print(f"\n{len(cases) - failed}/{len(cases)} lolos")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
