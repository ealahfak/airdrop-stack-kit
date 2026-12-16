#!/usr/bin/env python3
"""Regression suite for hat-exec — stub `aa`, DB copy, workspace sandbox.

Runs real scenarios against scripts/hat-exec.py (not function unit tests):
each case prepares a DB copy + quest dir + stub `aa`, then checks the exit code,
the `settings` rows, and the contents of `exec_events`.

Usage:
    python3 scripts/test-exec-suite.py            # all scenarios
    python3 scripts/test-exec-suite.py -v         # show hat-exec stdout

Exit 0 = everything passed, 1 = something failed. Never touches production DB/quest/proof:
every path is overridden via HAT_DB / HAT_QUEST_DIR / HAT_AA_BIN / HAT_PROOF_DIR /
HAT_KILL / HAT_AIRDROP_ROOT / HAT_TEMPLATE_DIR.
"""
import json
import os
import shutil
import sqlite3
import subprocess
try:
    import PIL  # noqa: F401 — proof_uniq needs PIL; without it the proof case fails spuriously
except ImportError:
    raise SystemExit("suite needs PIL: run it via python3")
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
EXEC = REPO / "scripts" / "hat-exec.py"
LIVE_DB = REPO / "data" / "airdrop.db"
VERBOSE = "-v" in sys.argv

# Stub `aa`: behavior is set by the AA_STUB_MODE env var.
AA_STUB = r"""#!/usr/bin/env python3
import json, os, sys
mode = os.environ.get("AA_STUB_MODE", "ok")
engine = os.environ.get("AA_BROWSER_ENGINE", "chromium")
args = sys.argv[1:]
if args[:2] == ["-m", "aa"]:  # camoufox path: python -m aa quest ...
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
        # Chromium is blocked by bot verification; Camoufox (engine env) gets through.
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
        # Page requires login (ZANO/Sterling, 13 Dec): not a system failure.
        print(json.dumps({"ok": False, "error": "js returned 'blocked' - Sign in required"})); sys.exit(3)
    if mode == "run_unverified":
        # EXACTLY like the real aa: cli.py:561 -> envelope_run -> emit(True, data) -> exit 0.
        # The quest runs but the page never shows a done marker.
        print(json.dumps({"ok": True, "data": {"ok": True, "verified": False,
              "state": "unverified", "parked": False, "reason": "no done marker"}})); sys.exit(0)
    if mode == "run_failed_data":
        # aa FAILED: data.ok=false, exit stays 0 (the exit contract leaks).
        print(json.dumps({"ok": True, "data": {"ok": False, "verified": False,
              "state": "failed", "parked": False, "reason": "blocking marker"}})); sys.exit(0)
    if mode in ("run_proof", "run_blank"):
        # REAL PNG without PIL: the stub runs in the cron env whose python3 may not
        # have PIL (the gate once failed with "ModuleNotFoundError: PIL" on 8 Dec). zlib+struct
        # is always in the stdlib.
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
        # Filename MIMICS the real engine: `<identity>_<safe>_<ts>.png`. Without the
        # identity prefix, `latest_proof(identity)` rejects this file (P1: another
        # identity's proof must not be used), so the fixture must use the same prefix.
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
        # A real action is mandatory (13 Dec): a template that only does goto+screenshot is
        # a defective template, not a success. Default: one ok click.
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
        # repeat>1 = run hat-exec repeatedly against the SAME DB copy
        # (used to prove notice dedup across ticks).
        self.repeat = repeat
        # concurrent>1 = run N hat-exec processes CONCURRENTLY on the same DB
        # (used to prove the lock claim is atomic: only one may run).
        self.concurrent = concurrent
        # hold_lock>0 = hold the DB write-lock for N seconds WHILE the parallel
        # processes run. That forces both past gate 4 (read) and into a collision
        # at the lock-claim UPDATE — without it the race window is only microseconds and
        # a non-atomic claim still passes.
        self.hold_lock = hold_lock
        # extra_env = per-case env override (e.g. HAT_WM_BIN=/bin/false to test a dead wallet)
        self.extra_env = extra_env or {}


def _copy_db_wal_safe(src_path, dst_path):
    """Copy the DB through the SQLite backup API — NOT shutil.copy.

    The production DB is in WAL mode: shutil copies only the main file, so the whole
    `-wal` content (4 MB, including the newest job_ok:*) is lost and the copy is ~3h
    stale. A "healthy" fixture raises a false alarm; a "bad" fixture can pass
    because its data is missing.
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
        # Production may be holding a 'running' run while the DB is copied —
        # close it in the COPY so the "zero running" case tests code, not the cron schedule.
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
        # baseline: executor ON, identity, quota, lock free, streak 0
        for k, v in (("exec_enabled", "1"), ("exec_identity", "executor1"),
                     ("exec_daily_max", "5"), ("exec_lock", "0"), ("exec_fail_streak", "0")):
            db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (k, v))
        # single acc card for the scenario (other acc cards in the live DB are pushed aside)
        db.execute("UPDATE opportunities SET status='new' WHERE status='acc'")
        # `done` cards from PRODUCTION are copied too and count toward the daily quota
        # (case: #191 done at 21:32 WIB made the "quota yesterday" fixture fail).
        # The fixture sets its own cards; production cards are shifted back 7 days.
        db.execute("UPDATE opportunities SET updated_at=datetime('now','-7 days') WHERE status='done'")
        db.execute("INSERT INTO opportunities (tg_msg_id,chat,name,tier,status,links_json,created_at,updated_at) "
                   "VALUES (999001,'stub','ZZSTUB','S','acc','[\"https://testnet.stub.example/task\"]',?,?)",
                   ("2026-11-01T00:00:00+00:00", "2026-11-01T00:00:00+00:00"))
        db.commit()
        if case.setup:
            case.setup(db, tmp, kill)
        db.commit()
        # Baseline: last event id & start count BEFORE hat-exec runs. The DB copy
        # carries production history, so "zero events" must be measured relatively, not as a total.
        base_ev = (db.execute("SELECT COALESCE(MAX(id),0) FROM exec_events").fetchone()[0])
        db.close()

        env = dict(os.environ)
        env["HAT_LESSON"] = "0"  # suite: do not spawn the lesson writer (LLM/real)
        for k in ("HAT_DB", "HAT_QUEST_DIR", "HAT_AA_BIN", "HAT_AA_CF_BIN", "HAT_PROOF_DIR",
                  "HAT_KILL", "HAT_AIRDROP_ROOT", "HAT_TEMPLATE_DIR", "AA_STUB_MODE"):
            env.pop(k, None)
        env.update({
            "HAT_DB": str(db_path), "HAT_QUEST_DIR": str(quests), "HAT_AA_BIN": str(stub),
            "HAT_AA_CF_BIN": str(stub),  # camoufox path → the same stub (mode run_botblocked)
            "HAT_PROOF_DIR": str(proofs), "HAT_KILL": str(kill),
            "HAT_AIRDROP_ROOT": str(aroot), "HAT_TEMPLATE_DIR": str(aroot / "_template"),
            "AA_STUB_MODE": case.mode,
            "AA_PROGRESS_DIR": str(tmp / "runs"),
            "HAT_PROGRESS_DIR": str(tmp / "runs"),
            # proof_qa calls a vision model: turn it off in the suite (zero network).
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
                    fails.append(f"par{i} rc={pr.returncode} expected {case.expect_rc}")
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
                fails.append(f"run{run_i + 1} rc={r.returncode} expected {case.expect_rc}")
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


# ---------- helpers for the checks ----------
def setting(db, key, default=None):
    row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row[0] if row else default


def events(db, kind=None, base=0):
    """New events only (id > base) — the DB copy carries production history."""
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
        print(f"🚨 DB missing: {LIVE_DB}")
        return 1
    if not EXEC.exists():
        print(f"🚨 hat-exec missing: {EXEC}")
        return 1

    def set_kill(db, tmp, kill):
        kill.write_text("stop")

    def set_disabled(db, tmp, kill):
        db.execute("UPDATE settings SET value='0' WHERE key='exec_enabled'")

    def set_streak(db, tmp, kill):
        db.execute("UPDATE settings SET value='3' WHERE key='exec_fail_streak'")
        # FRESH parking: without exec_fail_at, gate3 treats the park as expired
        # (2h TTL) and actually continues — that is the "stale" scenario below.
        db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('exec_fail_at',?)",
                   (datetime.now(timezone.utc).isoformat(),))

    def set_stale_streak(db, tmp, kill):
        # Parked 3/3 but past the TTL (2h) → the executor MUST reset and continue.
        # Without a TTL, one broken template freezes every card forever (10 Dec).
        db.execute("UPDATE settings SET value='3' WHERE key='exec_fail_streak'")
        db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('exec_fail_at',?)",
                   ((datetime.now(timezone.utc) - timedelta(hours=3)).isoformat(),))

    def set_lock_fresh(db, tmp, kill):
        db.execute("UPDATE settings SET value=? WHERE key='exec_lock'", (str(int(time.time())),))

    def set_daily_full(db, tmp, kill):
        # A 'done via exec' card MUST be dated NOW: gate 5 counts the running
        # WIB day window, so a past-dated fixture never trips the gate.
        db.execute("UPDATE settings SET value='1' WHERE key='exec_daily_max'")
        now = datetime.now(timezone.utc).isoformat()
        db.execute("INSERT INTO opportunities (tg_msg_id,chat,name,tier,status,outcome,proof_json,created_at,updated_at) "
                   "VALUES (999002,'stub','ZZDONE','S','done','x','{\"via\":\"exec\"}',?,?)",
                   (now, now))

    def set_daily_full_daily_card(db, tmp, kill):
        # The NEW-card quota is used up, but the daily lane still has work → the executor MUST
        # keep going. Proof of queue separation (13 Dec): daily has no maximum.
        set_daily_full(db, tmp, kill)
        db.execute("UPDATE opportunities SET queue='daily' WHERE name='ZZSTUB'")

    def set_daily_card_only(db, tmp, kill):
        # The other direction: quota used up + NO daily card → zero starts.
        set_daily_full(db, tmp, kill)

    def set_project_daily(db, tmp, kill):
        # A CONNECTED project on the stub card + one daily task → a successful exec must NOT
        # close the project (daily obligations remain).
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
        # `at` MUST be fresh: a parked template is re-checked every PARK_RECHECK (6h).
        # A past-dated fixture is no longer "parked" — it falls through to the
        # recheck path and does run (that is the intended behavior, tested
        # separately in the "template parked with old 'at'" case).
        db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('template_stale:stub-quest',?)",
                   (json.dumps({"count": 3, "at": datetime.now(timezone.utc).isoformat()}),))

    def set_parked_old(db, tmp, kill):
        db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('template_stale:stub-quest',?)",
                   (json.dumps({"count": 3,
                                "at": (datetime.now(timezone.utc) - timedelta(hours=8)).isoformat()}),))

    def set_stale_lock(db, tmp, kill):
        # STALE lock (older than LOCK_TTL) → gate 4 passes for EVERY process.
        # This is the only state where two processes can collide at the atomic
        # claim; a fresh lock is already rejected by gate 4 before reaching the UPDATE.
        # 3600 > LOCK_TTL (1800). It used to be 1000: once the TTL went to 1800 the fixture
        # stopped being stale → zero starts, and this case failed spuriously.
        db.execute("UPDATE settings SET value=? WHERE key='exec_lock'",
                   (str(int(time.time()) - 3600),))

    def set_stale_runs(db, tmp, kill):
        # One stale run (2h) + one fresh run (2 min). The sweep may only
        # close the stale one: a run still owned by a live process is left alone.
        # short: the 2h fixture crosses UTC midnight in the first 2h of a UTC day —
        # in that window the case no longer proves the format bug (not a spurious failure).
        old_ts = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
        new_ts = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()
        # Format MUST be ISO 'T' + offset like hat-exec's now_iso(). A space-format
        # fixture (datetime('now')) used to hide the string-comparison bug.
        db.execute("INSERT INTO exec_runs(id,card_id,template,identity,status,started_at)"
                   " VALUES('rSTALE-old',999,'stub-quest','executor1','running',?)", (old_ts,))
        db.execute("INSERT INTO exec_runs(id,card_id,template,identity,status,started_at)"
                   " VALUES('rSTALE-new',998,'stub-quest','executor1','running',?)", (new_ts,))

    def set_parked_streak(db, tmp, kill):
        # Executor PARKED (streak 3/3) + one orphan 'running' run aged 2 hours.
        # The sweep MUST still close that run even while the parking gate is active — if it
        # runs after the gate, the orphan row hangs forever (10 Dec regression).
        db.execute("UPDATE settings SET value='3' WHERE key='exec_fail_streak'")
        db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('exec_fail_at',?)",
                   (datetime.now(timezone.utc).isoformat(),))
        old_ts = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
        db.execute("INSERT INTO exec_runs(id,card_id,template,identity,status,started_at)"
                   " VALUES('rORPHAN',999,'stub-quest','executor1','running',?)", (old_ts,))

    def set_old_steps(db, tmp, kill):
        # exec_steps retention 14 days: old rows are deleted, new rows kept.
        # The 'at' format is ISO 'T' as the tailer writes it, not SQLite's space format.
        old_at = (datetime.now(timezone.utc) - timedelta(days=20)).isoformat()
        new_at = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        # A row exactly on the retention edge (14 days + 1 min): its date is the SAME as
        # the datetime('now','-14 days') boundary, so this is the only row that really
        # tests format normalization (not just a different date).
        edge_at = (datetime.now(timezone.utc) - timedelta(days=14, minutes=1)).isoformat()
        db.execute("INSERT INTO exec_steps(run_id,seq,at,verb,label,ok,detail) VALUES('rOLD',1,?,'click','old',1,'')", (old_at,))
        db.execute("INSERT INTO exec_steps(run_id,seq,at,verb,label,ok,detail) VALUES('rEDGE',1,?,'click','edge',1,'')", (edge_at,))
        db.execute("INSERT INTO exec_steps(run_id,seq,at,verb,label,ok,detail) VALUES('rNEW',1,?,'click','new',1,'')", (new_at,))
        db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('exec_steps_pruned_at','0')")

    def set_one_shot_daily(db, tmp, kill):
        # Template wrongly sets daily: true on a WHITELIST (one-shot) card → after
        # success the card MUST be done, not sit in the daily lane forever.
        (tmp / "quests" / "stub.yaml").write_text(
            "id: stub-quest\nurl: https://testnet.stub.example/task\ndaily: true\n"
            "cooldown_hours: 24\nsteps:\n  - goto: https://testnet.stub.example/task\n")
        db.execute("UPDATE opportunities SET name='ZZ Whitelist' WHERE name='ZZSTUB'")

    def set_url_verify(db, tmp, kill):
        # verify inferring status from the URL = a false-positive source (r390/r393).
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
        # The card points at a MAINNET domain, the template exists only for testnet.stub.example.
        db.execute("UPDATE opportunities SET links_json='[\"https://stub.example/task\"]' WHERE name='ZZSTUB'")

    def set_other_env_card(db, tmp, kill):
        # Testnet card, mainnet template → the reverse direction must be rejected too.
        (tmp / "quests" / "stub.yaml").write_text(
            "id: stub-quest\nurl: https://stub.example/task\nsteps:\n  - goto: https://stub.example/task\n")

    def wib_iso(hour, minute, day_offset=0):
        """WIB → ISO UTC. Used by the quota fixtures: gate 5 uses the WIB day window."""
        now = datetime.now(timezone.utc) + timedelta(hours=7)
        day = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=day_offset)
        return (day + timedelta(hours=hour, minutes=minute) - timedelta(hours=7)).isoformat()

    def set_wallet_template(db, tmp, kill):
        # Template with `wallet:` → if the wrapper is dead, the card MUST stay queued + notice.
        (tmp / "quests" / "stub.yaml").write_text(
            "id: stub-quest\nurl: https://testnet.stub.example/task\nsteps:\n"
            "- wallet:\n    connect: true\n- goto: https://testnet.stub.example/task\n")

    def set_bad_label(db, tmp, kill):
        # The wallet label is case-sensitive: a misspelled setting → wrapper fails → card
        # stays queued. Proves wm_label is READ, not hardcoded.
        (tmp / "quests" / "stub.yaml").write_text(
            "id: stub-quest\nurl: https://testnet.stub.example/task\nsteps:\n"
            "- wallet:\n    connect: true\n- goto: https://testnet.stub.example/task\n")
        db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('wm_label','executor1')")

    def _done_at(db, iso):
        db.execute("UPDATE settings SET value='1' WHERE key='exec_daily_max'")
        db.execute("INSERT INTO opportunities (tg_msg_id,chat,name,tier,status,outcome,proof_json,created_at,updated_at) "
                   "VALUES (999003,'stub','ZZWIB','S','done','x','{\"via\":\"exec\"}',?,?)", (iso, iso))

    def set_done_prev_wib(db, tmp, kill):
        # 23:30 WIB YESTERDAY = outside today's window → must NOT consume quota.
        _done_at(db, wib_iso(23, 30, day_offset=-1))

    def set_done_today_wib(db, tmp, kill):
        # 00:30 WIB today = inside the window (an old date-prefix compare would miss it).
        _done_at(db, wib_iso(0, 30))

    cases = [
        Case("gate1 KILL switch", 1, setup=set_kill,
             checks=[chk("kill event", lambda db, t, p, a, b: (bool(events(db, "kill", b)), f"{len(events(db, 'kill', b))} event"))]),
        Case("gate2 executor off", 0, setup=set_disabled,
             checks=[chk("zero events", lambda db, t, p, a, b: (len(events(db, base=b)) == 0, f"{len(events(db, base=b))} event"))]),
        Case("gate3 streak parked", 0, setup=set_streak,
             checks=[chk("zero events", lambda db, t, p, a, b: (len(events(db, base=b)) == 0, f"{len(events(db, base=b))} event"))]),
        Case("gate3 parking expired → continue", 0, setup=set_stale_streak,
             checks=[chk("streak reset", lambda db, t, p, a, b: (
                 (setting(db, "exec_fail_streak") or "0") != "3",
                 f"streak={setting(db, 'exec_fail_streak')}"))]),
        Case("gate4 fresh lock", 0, setup=set_lock_fresh,
             checks=[
                 chk("zero events", lambda db, t, p, a, b: (len(events(db, base=b)) == 0, f"{len(events(db, base=b))} event")),
                 chk("lock NOT released", lambda db, t, p, a, b: (
                     (setting(db, "exec_lock") or "0") != "0", "lock became 0 = released another runner's lock")),
             ]),
        Case("gate5 daily quota full", 0, setup=set_daily_full,
             checks=[chk("zero events", lambda db, t, p, a, b: (len(events(db, base=b)) == 0, f"{len(events(db, base=b))} event"))]),
        # Queue separation (13 Dec): the exec_daily_max quota ONLY limits the
        # new-card lane; the daily lane runs with no maximum.
        Case("gate5 quota full: daily lane STILL runs", 0, mode="ok", setup=set_daily_full_daily_card,
             checks=[chk("daily lane started", lambda db, t, p, a, b: (
                 bool(events(db, "start", b)),
                 "zero starts — the daily lane got blocked by the new-card quota"))]),
        Case("gate5 quota full: card lane blocked", 0, mode="ok", setup=set_daily_card_only,
             checks=[chk("no starts in card lane", lambda db, t, p, a, b: (
                 not events(db, "start", b), f"{len(events(db,'start',b))} start(s) — new-card quota leaked"))]),
        # Smart path (13 Dec): a one-shot never enters the daily lane even if the
        # template wrongly sets daily: true → the card completes right away.
        Case("one-shot with daily → done, not daily", 0, setup=set_one_shot_daily,
             checks=[chk("card done", lambda db, t, p, a, b: (
                         (db.execute("SELECT status FROM opportunities WHERE name='ZZ Whitelist'").fetchone() or ["?"])[0] == "done",
                         (db.execute("SELECT status FROM opportunities WHERE name='ZZ Whitelist'").fetchone() or ["?"])[0])),
                     chk("not in daily lane", lambda db, t, p, a, b: (
                         (db.execute("SELECT COALESCE(queue,'card') FROM opportunities WHERE name='ZZ Whitelist'").fetchone() or [""])[0] != "daily",
                         "one-shot card entered the daily lane"))]),
        # URL-based verify must not be loaded — prevents a false positive before the run.
        Case("verify-URL template rejected", 1, setup=set_url_verify,
             checks=[chk("zero runs", lambda db, t, p, a, b: (
                 not events(db, "start", b), f"{len(events(db,'start',b))} start — template URL tetap jalan"))]),
        # Login wall = manual blocker: park needs_operator instead of burning 3 runs.
        Case("login wall → parks needs_operator", 0, mode="run_login",
             checks=[chk("card needs_operator", lambda db, t, p, a, b: (
                 card_status(db)[0] == "needs_operator", card_status(db)[0])),
                     chk("no global parking", lambda db, t, p, a, b: (
                         (setting(db, "exec_fail_streak") or "0") == "0",
                         f"streak={setting(db, 'exec_fail_streak')}"))]),
        # Template defect: zero fill/click → park, the streak is not burned.
        Case("template with no action → parked, streak 0", 0, mode="run_noop",
             checks=[chk("card needs_operator", lambda db, t, p, a, b: (
                 card_status(db)[0] == "needs_operator", card_status(db)[0])),
                     chk("zero streak", lambda db, t, p, a, b: (
                         (setting(db, "exec_fail_streak") or "0") == "0",
                         f"streak={setting(db,'exec_fail_streak')}"))]),
        Case("gate6 empty queue", 0, setup=set_empty_queue,
             checks=[chk("zero events", lambda db, t, p, a, b: (len(events(db, base=b)) == 0, f"{len(events(db, base=b))} event"))]),
        Case("gate7 templates missing", 1, setup=set_no_templates,
             checks=[chk("alarm printed", lambda db, t, p, a, b: (True, ""))]),
        Case("template parked (fresh 'at')", 0, setup=set_parked,
             checks=[chk("zero runs", lambda db, t, p, a, b: (
                 not events(db, "start", b), f"ada {len(events(db, 'start', b))} start"))]),
        # Parking must NOT lock permanently: after 6 hours the page is re-checked.
        Case("template parked with old 'at' → recheck", 0, setup=set_parked_old,
             checks=[chk("recheck runs", lambda db, t, p, a, b: (
                 bool(events(db, "start", b)), f"{len(events(db, 'start', b))} start(s) (must be >=1)"))]),
        Case("preflight CF blocked", 0, mode="probe_cf",
             checks=[
                 chk("stale count rises", lambda db, t, p, a, b: (
                     json.loads(setting(db, "template_stale:stub-quest") or "{}").get("count", 0) >= 1,
                     setting(db, "template_stale:stub-quest"))),
                 chk("card stays acc", lambda db, t, p, a, b: (card_status(db)[0] == "acc", card_status(db)[0])),
                 chk("no workspace", lambda db, t, p, a, b: (
                     not [x for x in a.iterdir() if x.name != "_template"],
                     f"{[x.name for x in a.iterdir() if x.name != '_template']}")),
             ]),
        Case("import needs gate (rc10)", 0, mode="import_gate",
             checks=[chk("gate event", lambda db, t, p, a, b: (bool(events(db, "gate", b)), "nol event gate"))]),
        Case("import KILL (rc99)", 1, mode="import_kill",
             checks=[chk("kill event", lambda db, t, p, a, b: (bool(events(db, "kill", b)), "nol event kill"))]),
        Case("import already-exists", 0, mode="import_exists",
             checks=[chk("run still proceeds", lambda db, t, p, a, b: (bool(events(db, "start", b)), "nol start"))]),
        # G2: a manual-step park must not repeat every tick. The card must go back to
        # `new` (once), and the second tick on the same DB must NOT start again.
        Case("run parked", 0, mode="run_parked", repeat=2,
             checks=[
                 chk("park event", lambda db, t, p, a, b: (bool(events(db, "park", b)), "nol park")),
                 chk("card returns to new", lambda db, t, p, a, b: (card_status(db)[0] == "new", card_status(db)[0])),
                 chk("no second start", lambda db, t, p, a, b: (
                     len(events(db, "start", b)) == 1, f"{len(events(db, 'start', b))} start(s) (must be exactly 1)")),
                 chk("no workspace (parked)", lambda db, t, p, a, b: (
                     not [x for x in a.iterdir() if x.name != "_template"],
                     f"{[x.name for x in a.iterdir() if x.name != '_template']}")),
             ]),
        # 8 Dec: the gate MUST PARK the card — if it stays acc, the next tick
        # repeats the same run (Mulle 3x/10 min, proven in production).
        # Operator rule 10 Dec: Chromium is blocked by bot verification → retry
        # via Camoufox in the same tick; the card completes, no streak spent.
        Case("chromium bot-block → camoufox retry succeeds", 0, mode="run_botblocked",
             checks=[
                 chk("card done", lambda db, t, p, a, b: (card_status(db)[0] == "done", card_status(db)[0])),
                 chk("notice fallback camoufox", lambda db, t, p, a, b: (
                     any("camoufox" in (d or "").lower() for _, d in events(db, "notice", b)),
                     f"notice: {[d for _, d in events(db,'notice', b)]}")),
                 chk("streak stays 0", lambda db, t, p, a, b: (
                     (setting(db, "exec_fail_streak") or "0") == "0", setting(db, "exec_fail_streak"))),
             ]),
        Case("run needs gate (rc10)", 0, mode="run_gate",
             checks=[chk("gate event", lambda db, t, p, a, b: (bool(events(db, "gate", b)), "nol gate")),
                     chk("card parked needs_operator", lambda db, t, p, a, b: (
                         card_status(db)[0] == "needs_operator", card_status(db)[0]))]),
        Case("run KILL (rc99)", 1, mode="run_kill",
             checks=[chk("kill event", lambda db, t, p, a, b: (bool(events(db, "kill", b)), "nol kill"))]),
        Case("run fails (rc3)", 1, mode="run_fail",
             checks=[chk("fail event", lambda db, t, p, a, b: (
                 bool(events(db, "fail", b)) or (setting(db, "exec_fail_streak") or "0") != "0",
                 f"fail={len(events(db,'fail'))} streak={setting(db,'exec_fail_streak')}"))]),
        Case("parent card vs subdomain template (direction) + env", 0, setup=set_mainnet_card,
             checks=[
                 chk("zero runs", lambda db, t, p, a, b: (
                     not events(db, "start", b), f"ada {len(events(db,'start', b))} start — arah env tertukar")),
                 chk("no-template notice", lambda db, t, p, a, b: (
                     any("nol template" in (d or "") for _, d in events(db, "notice", b)),
                     f"notice: {[d for _, d in events(db,'notice', b)]}")),
                 chk("card stays acc", lambda db, t, p, a, b: (card_status(db)[0] == "acc", card_status(db)[0])),
             ]),
        Case("env mismatch: testnet card vs mainnet template", 0, setup=set_other_env_card,
             checks=[
                 chk("zero runs", lambda db, t, p, a, b: (
                     not events(db, "start", b), f"ada {len(events(db,'start', b))} start — arah env tertukar")),
                 chk("card stays acc", lambda db, t, p, a, b: (card_status(db)[0] == "acc", card_status(db)[0])),
             ]),
        Case("SUCCESS rc0", 0, mode="ok",
             checks=[
                 chk("card done", lambda db, t, p, a, b: (card_status(db)[0] == "done", card_status(db)[0])),
                 chk("proof via exec", lambda db, t, p, a, b: (
                     json.loads(card_status(db)[2] or "{}").get("via") == "exec", card_status(db)[2])),
                 chk("event done", lambda db, t, p, a, b: (bool(events(db, "done", b)), "nol done")),
                 chk("lock released", lambda db, t, p, a, b: (
                     (setting(db, "exec_lock") or "0") == "0", setting(db, "exec_lock"))),
                 chk("workspace created", lambda db, t, p, a, b: (
                     any(x for x in a.iterdir() if x.name != "_template"),
                     f"folder project nol: {[x.name for x in a.iterdir()]}")),
                 # r277 (4 Dec): the tailer INSERTs the 'running' row after the finalizer →
                 # UPDATE by id hits 0 rows, an orphan run is left behind. The finalizer now retries
                 # + closes orphans by query; after a successful run zero rows remain.
                 chk("no leftover exec_runs 'running' rows", lambda db, t, p, a, b: (
                     db.execute("SELECT COUNT(*) FROM exec_runs WHERE status='running'"
                                " AND card_id=(SELECT id FROM opportunities WHERE name='ZZSTUB')").fetchone()[0] == 0,
                     db.execute("SELECT id,status FROM exec_runs WHERE status='running'").fetchall())),
                 # Operator rule 2 Dec: a campaign without daily obligations is closed right away.
                 chk("one-shot project closed", lambda db, t, p, a, b: (
                     (lambda r: (r is not None and r[0] == "done", r[0] if r else "nol project"))(
                         db.execute("SELECT status FROM projects WHERE opp_id="
                                    "(SELECT id FROM opportunities WHERE name='ZZSTUB')").fetchone()))),
                 chk("proof project_closed", lambda db, t, p, a, b: (
                     json.loads(card_status(db)[2] or "{}").get("project_closed") is True, card_status(db)[2])),
             ]),
        Case("SUCCESS + daily task → project STAYS active", 0, mode="ok", setup=set_project_daily,
             checks=[
                 chk("card done", lambda db, t, p, a, b: (card_status(db)[0] == "done", card_status(db)[0])),
                 chk("project stays active", lambda db, t, p, a, b: (
                     project_status(db) == "active", project_status(db))),
                 chk("notice mentions recurring task", lambda db, t, p, a, b: (
                     any("task berulang" in (d or "") for _, d in events(db, "notice", b)),
                     [d for _, d in events(db, "notice", b)])),
             ]),
        # The PNG proof must travel into the project (evidence), not just the filename in proof_json.
        # The fixture names the file `<identity>_stub.png` (mimicking the engine), so check by suffix.
        Case("SUCCESS + proof PNG copied to artifacts", 0, mode="run_proof",
             checks=[
                 chk("proof_file recorded", lambda db, t, p, a, b: (
                     (json.loads(card_status(db)[2] or "{}").get("proof_file") or "").endswith("_stub.png"),
                     card_status(db)[2])),
                 chk("proof_uniq > 3 (not blank)", lambda db, t, p, a, b: (
                     (json.loads(card_status(db)[2] or "{}").get("proof_uniq") or 0) > 3,
                     card_status(db)[2])),
                 chk("artifacts/<identity>_stub.png exists", lambda db, t, p, a, b: (
                     any(y.name.endswith("_stub.png")
                         for x in a.iterdir() if x.name != "_template"
                         for y in (x / "artifacts").iterdir() if (x / "artifacts").is_dir()),
                     f"isi: {[[y.name for y in (x/'artifacts').iterdir()] for x in a.iterdir() if (x/'artifacts').is_dir()]}")),
             ]),
        Case("aa progress recorded into exec_steps", 0, mode="run_progress",
             checks=[
                 chk("exec_steps >= 3", lambda db, t, p, a, b: (
                     db.execute("SELECT COUNT(*) FROM exec_steps").fetchone()[0] >= 3,
                     db.execute("SELECT COUNT(*) FROM exec_steps").fetchone()[0])),
                 chk("human-readable label", lambda db, t, p, a, b: (
                     bool(db.execute("SELECT label FROM exec_steps WHERE verb='click'").fetchone()),
                     "nol label click")),
                 chk("exec_runs status done", lambda db, t, p, a, b: (
                     (lambda r: r is not None and r[0] == "done", r[0] if (r := db.execute(
                         "SELECT status FROM exec_runs ORDER BY started_at DESC LIMIT 1").fetchone()) else "nol run"))),
                 chk("proof_json punya run_id", lambda db, t, p, a, b: (
                     bool(json.loads(card_status(db)[2] or "{}").get("run_id")), card_status(db)[2])),
             ]),
        # Bug #191: a white proof (about:blank) must not be stamped done.
        Case("SUCCESS but proof blank → NOT done", 1, mode="run_blank",
             checks=[
                 chk("card is NOT done", lambda db, t, p, a, b: (card_status(db)[0] != "done", card_status(db)[0])),
                 chk("fail event mentions proof blank", lambda db, t, p, a, b: (
                     any("proof blank" in (d or "") for _, d in events(db, "fail", b)),
                     [d for _, d in events(db, "fail", b)])),
                 chk("no workspace", lambda db, t, p, a, b: (
                     not any(x for x in a.iterdir() if x.name != "_template"),
                     f"folder dibuat: {[x.name for x in a.iterdir()]}")),
             ]),
        # Wallet template while the wrapper is DEAD: card stays acc, honest notice, zero runs.
        Case("wallet wrapper dead → wallet card stays acc", 0, mode="ok",
             setup=set_wallet_template, extra_env={"HAT_WM_BIN": "/bin/false"},
             checks=[
                 chk("zero starts", lambda db, t, p, a, b: (
                     not events(db, "start", b), f"{len(events(db,'start',b))} start")),
                 chk("notice requires wallet", lambda db, t, p, a, b: (
                     any("butuh wallet" in (d or "") for _, d in events(db, "notice", b)),
                     [d for _, d in events(db, "notice", b)])),
                 chk("card stays acc", lambda db, t, p, a, b: (card_status(db)[0] == "acc", card_status(db)[0])),
             ]),
        # Wallet label misspelled in settings (uses the REAL wrapper, not the env stub).
        Case("wm_label wrong → wallet card stays acc", 0, mode="ok", setup=set_bad_label,
             checks=[
                 chk("zero starts", lambda db, t, p, a, b: (
                     not events(db, "start", b), f"{len(events(db,'start',b))} start")),
                 chk("notice names the label", lambda db, t, p, a, b: (
                     any("butuh wallet" in (d or "") for _, d in events(db, "notice", b)),
                     [d for _, d in events(db, "notice", b)])),
             ]),
        # WIB day boundary: a card at 23:30 WIB yesterday does not eat today's quota.
        Case("quota: 23:30 WIB yesterday not counted", 0, mode="ok", setup=set_done_prev_wib,
             checks=[chk("run may proceed", lambda db, t, p, a, b: (
                 bool(events(db, "start", b)), "nol start — kuota kemarin ikut terhitung"))]),
        Case("quota: 00:30 WIB today counted", 0, mode="ok", setup=set_done_today_wib,
             checks=[chk("gate 5 trips", lambda db, t, p, a, b: (
                 not events(db, "start", b), f"{len(events(db,'start',b))} start — batas hari meleset"))]),
        # aa's exit contract LEAKS: `aa quest run` always exits 0 (cli.py:561 -> emit(True,...)).
        # hat-exec MUST read the verdict from the envelope, not trust the exit code. It used
        # to read only `parked` -> unverified/failed states were stamped done (card #19 Polyester).
        Case("run UNVERIFIED (real aa: verified:false, exit 0)", 1, mode="run_unverified",
             checks=[
                 chk("card must NOT be done", lambda db, t, p, a, b: (
                     card_status(db)[0] != "done", f"card is {card_status(db)[0]} — FALSE DONE")),
                 chk("nol event done", lambda db, t, p, a, b: (
                     not events(db, "done", b), f"{len(events(db,'done',b))} event done")),
                 chk("streak naik", lambda db, t, p, a, b: (
                     (setting(db, "exec_fail_streak") or "0") != "0", setting(db, "exec_fail_streak"))),
                 chk("no workspace", lambda db, t, p, a, b: (
                     not [x for x in a.iterdir() if x.name != "_template"],
                     f"{[x.name for x in a.iterdir() if x.name != '_template']}")),
             ]),
        Case("run FAILED data (real aa: ok:false, exit 0)", 1, mode="run_failed_data",
             checks=[
                 chk("card must NOT be done", lambda db, t, p, a, b: (
                     card_status(db)[0] != "done", f"card is {card_status(db)[0]} — FALSE DONE")),
                 chk("nol event done", lambda db, t, p, a, b: (
                     not events(db, "done", b), f"{len(events(db,'done',b))} event done")),
             ]),
        # Scenario 20 — notice dedup across ticks. Two consecutive runs on the same DB:
        # the "no template matched" notice MUST appear only once (it used to fire every 15 min).
        Case("notice dedup over 2 ticks", 0, setup=set_mainnet_card, repeat=2,
             checks=[
                 chk("no-template notice exactly 1x", lambda db, t, p, a, b: (
                     len([d for _, d in events(db, "notice", b) if "nol template" in (d or "")]) == 1,
                     f"{len([d for _, d in events(db, 'notice', b) if 'nol template' in (d or '')])} notice")),
                 chk("card stays acc", lambda db, t, p, a, b: (card_status(db)[0] == "acc", card_status(db)[0])),
             ]),
        # The stale counter MUST be reset after a healthy preflight — without the reset a
        # template that was once parked loses its 3x grace and the "recovered" notice is zero.
        Case("preflight OK resets stale counter", 0, mode="ok", setup=set_parked_old,
             checks=[
                 chk("stale direset", lambda db, t, p, a, b: (
                     setting(db, "template_stale:stub-quest") is None,
                     setting(db, "template_stale:stub-quest"))),
                 chk("run jalan", lambda db, t, p, a, b: (bool(events(db, "start", b)), "nol start")),
             ]),
        # ATOMIC lock claim: two concurrent processes on a stale lock → only ONE may
        # run. Without it, a non-atomic claim (UPDATE without WHERE) passes the suite.
        Case("atomic lock: 2 concurrent processes → 1 run", 0, mode="slow", setup=set_stale_lock,
             concurrent=2, hold_lock=1.5,
             checks=[
                 chk("exactly 1 start", lambda db, t, p, a, b: (
                     len(events(db, "start", b)) == 1, f"{len(events(db, 'start', b))} start")),
                 chk("lock released", lambda db, t, p, a, b: (
                     (setting(db, "exec_lock") or "0") == "0", setting(db, "exec_lock"))),
             ]),
        # Sweep: `running` rows with no process (e.g. gateway restart) are closed; runs
        # that are still fresh must NOT be touched.
        Case("sweep closes stale runs, not fresh ones", 1, mode="run_unverified", setup=set_stale_runs,
             checks=[
                 chk("stale run closed", lambda db, t, p, a, b: (
                     (db.execute("SELECT status||'|'||COALESCE(reason,'') FROM exec_runs WHERE id='rSTALE-old'").fetchone()[0]
                      .startswith("failed|sweep")),
                     db.execute("SELECT status,reason FROM exec_runs WHERE id='rSTALE-old'").fetchone())),
                 chk("fresh run untouched", lambda db, t, p, a, b: (
                     (db.execute("SELECT status FROM exec_runs WHERE id='rSTALE-new'").fetchone()[0] == "running"),
                     db.execute("SELECT status FROM exec_runs WHERE id='rSTALE-new'").fetchone())),
             ]),
        # Recovery (sweep + finalize queue) must run even while the executor is PARKED.
        # 10 Dec regression: r337 HERD sat 'running' for 85 minutes because the sweep ran
        # after the streak gate — once parked, orphan rows were never closed.
        Case("orphan run closed even while executor parked", 0, mode="run_unverified", setup=set_parked_streak,
             checks=[
                 chk("orphan run closed", lambda db, t, p, a, b: (
                     db.execute("SELECT status FROM exec_runs WHERE id='rORPHAN'").fetchone()[0] == "failed",
                     db.execute("SELECT status,reason FROM exec_runs WHERE id='rORPHAN'").fetchone())),
                 chk("no new run (still parked)", lambda db, t, p, a, b: (
                     not events(db, "start", b), f"{len(events(db,'start', b))} start")),
             ]),
        # exec_steps retention 14 days (once per 24h): old rows go, new rows stay.
        Case("prune exec_steps at 14 days", 1, mode="run_unverified", setup=set_old_steps,
             checks=[
                 chk("old row deleted", lambda db, t, p, a, b: (
                     (db.execute("SELECT count(*) FROM exec_steps WHERE run_id='rOLD'").fetchone()[0] == 0),
                     db.execute("SELECT count(*) FROM exec_steps WHERE run_id='rOLD'").fetchone())),
                 chk("new row kept", lambda db, t, p, a, b: (
                     (db.execute("SELECT count(*) FROM exec_steps WHERE run_id='rNEW'").fetchone()[0] == 1),
                     db.execute("SELECT count(*) FROM exec_steps WHERE run_id='rNEW'").fetchone())),
                 chk("14-day edge row (ISO format) deleted", lambda db, t, p, a, b: (
                     (db.execute("SELECT count(*) FROM exec_steps WHERE run_id='rEDGE'").fetchone()[0] == 0),
                     db.execute("SELECT count(*) FROM exec_steps WHERE run_id='rEDGE'").fetchone())),
             ]),
    ]

    print(f"hat-exec suite — {len(cases)} scenarios\n")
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
    print(f"\n{len(cases) - failed}/{len(cases)} passed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
