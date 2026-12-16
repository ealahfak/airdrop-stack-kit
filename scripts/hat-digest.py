#!/usr/bin/python3
"""Daily digest v2 (ported from v1 daily_digest.py) — no-agent cron, telegram delivery.

Differences from v1:
  * v2 DB (.), not the already-wiped v1.
  * "Done today" is read from `tasks.last_done_date` + `task_logs` — in v2 a
    manual tick does NOT write task_logs (that is only for the automation runner hook),
    so v1 reading only task_logs would always say "no ticks yet".
  * Day = WIB (Asia/Jakarta), consistent with src/lib/day.ts. Do NOT use raw
    datetime.now(): the host TZ can be UTC → the date is off by 7 hours.
  * Job health + alerts merged in from hat-digest (one morning digest, not two).
  * Sent via the tracker bot to the Universe group thread 9; failure → cron stdout.

Read-only for every table except settings job_ok:digest (the health marker).
"""
import json
import os
import re
import sqlite3
import sys
import urllib.request
from datetime import datetime, timedelta, timezone

DB = os.environ.get("HAT_DB") or "./data/airdrop.db"
# HAT_DB: sandbox override. Without it the digest CANNOT be tested on a DB copy —
# a gate you cannot point at a fixture can only be tested on production data.
ENV = "./.env.local"
WIB = timezone(timedelta(hours=7))
HARI = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
BULAN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

# Job age limits (minutes) — ONE source: hat_common.MAX_AGE_MIN (F0-B 30 Nov).
# This table used to be copied into the digest AND hardcoded as 2 jobs in heartbeat;
# a divergent copy = jobs dying silently. Now imported.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hat_common import MAX_AGE_MIN, job_health as _job_health  # noqa: E402
# NOTE 30 Nov 2026: digest.py v1 had a separate `poll_stale` threshold (a frozen poll
# >2 hours = dead). NOT ported — `poll` here is already 15m and job_health uses the
# newest job_ok/job_fail timestamp (P1-16 fix), so a poll frozen 3 hours already lands
# in `dead` via the 15m limit. The 120m threshold was only a looser duplicate.


def week_start(day: str) -> str:
    """Monday (WIB) of a YYYY-MM-DD date — mirrors weekStartOf() in src/lib/day.ts."""
    d = datetime.strptime(day, "%Y-%m-%d")
    return (d - timedelta(days=(d.weekday() % 7))).strftime("%Y-%m-%d")


def task_done(freq: str, last_done, today: str) -> bool:
    """Mirror of taskDone(): once = permanent, weekly = since Monday, daily = today."""
    if not last_done:
        return False
    if freq == "once":
        return True
    if freq == "weekly":
        return last_done >= week_start(today)
    return last_done == today


def job_health(con, now_utc):
    """Per-job health — ONE implementation in hat_common (F0-B 30 Nov).

    This function used to live here AND heartbeat had a hardcoded 2-job version;
    the two diverged. Now it delegates so they cannot differ.
    """
    return _job_health(con, now_utc)


def main() -> int:
    # F0-E (30 Nov): `--dry` prints the digest to stdout without sending to the group
    # and without writing job_ok:digest. Used for manual verification.
    dry = "--dry" in sys.argv
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    now_wib = datetime.now(WIB)
    now_utc = datetime.now(timezone.utc)
    today = now_wib.strftime("%Y-%m-%d")
    since = (now_utc - timedelta(hours=24)).isoformat()

    L = [f"📊 DIGEST — {HARI[now_wib.weekday()]}, {now_wib.day} {BULAN[now_wib.month - 1]} {now_wib.year}", ""]

    # --- ✅ done today: manual tick (last_done_date) + automation hook (task_logs) ---
    done = con.execute(
        """SELECT p.name, t.title, t.freq, t.last_done_date,
                  (SELECT MAX(tl.auto) FROM task_logs tl WHERE tl.task_id=t.id AND tl.day=?) auto_today
             FROM tasks t JOIN projects p ON p.id=t.project_id
            WHERE p.status='active' ORDER BY p.name, t.id""",
        (today,),
    ).fetchall()
    done_rows = [r for r in done if task_done(r["freq"], r["last_done_date"], today) or r["auto_today"]]
    L.append(f"✅ DONE TODAY ({len(done_rows)}/{len(done)})")
    if done_rows:
        by_proj = {}
        for r in done_rows:
            tag = " ⚡" if r["auto_today"] else ""
            by_proj.setdefault(r["name"], []).append(f"{r['title']}{tag}")
        for name, items in by_proj.items():
            L.append(f"• {name} — {' · '.join(items)}")
    else:
        L.append("• (no ticks today yet)")
    L.append("")

    # --- ⏳ due, not done ---
    due = [r for r in done if not (task_done(r["freq"], r["last_done_date"], today) or r["auto_today"])]
    L.append("⏳ DUE, NOT DONE")
    if due:
        by_proj = {}
        for r in due:
            last = f" (last {r['last_done_date'][5:].replace('-', '/')})" if r["last_done_date"] else ""
            by_proj.setdefault(r["name"], []).append(f"{r['title']}{last}")
        for name, items in by_proj.items():
            L.append(f"• {name} — {' · '.join(items)}")
    else:
        L.append("• none — every task is done 🎉")
    L.append("")

    # --- 24 hour cards ---
    new_cards = con.execute("SELECT COUNT(*) FROM opportunities WHERE created_at >= ?", (since,)).fetchone()[0]
    pending = con.execute("SELECT COUNT(*) FROM opportunities WHERE status='new'").fetchone()[0]
    acc = con.execute("SELECT COUNT(*) FROM opportunities WHERE status='acc'").fetchone()[0]
    garap = con.execute("SELECT COUNT(*) FROM opportunities WHERE status='garap'").fetchone()[0]
    L.append(f"🆕 New cards 24h: {new_cards} · pending: {pending} · ACC: {acc} · in progress: {garap}")
    L.append("")

    # --- 🙋 needs the operator ---
    L.append("🙋 NEEDS YOU")
    need = []
    try:
        q = con.execute("SELECT COUNT(*) FROM opportunities WHERE status='garap' AND outcome IS NULL").fetchone()[0]
        if q:
            need.append(f"🎯 {q} in-progress items have no outcome yet (fill it in the UI)")
    except sqlite3.Error:
        pass
    # ── P1: the count must reflect WORK load, not leftover rows in settings.
    # `COUNT(*) WHERE key LIKE 'probe_escalate:%'` used to count cards already
    # closed (status dup/skip/done) — the digest said "1 card awaiting review" while
    # card #90 had been dup for days. Now each row is joined to its card and only
    # counted when the card is still live (new/acc/garap).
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
            need.append(f"🧩 {len(hidup)} probe-escalation cards awaiting review — {', '.join(hidup[:3])}")
    except sqlite3.Error:
        pass
    try:
        # template_stale only "needs rewrite" once PARKED (count>=3).
        # count 1-2 = a momentary preflight failure, no operator hand needed.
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
            need.append(f"🛠️ {len(parkir)} templates parked (3x stale) — need rewrite: {', '.join(parkir[:3])}")
    except sqlite3.Error:
        pass
    L.extend([f"• {x}" for x in need] if need else ["• none — nothing is waiting on you"])
    L.append("")

    # --- ℹ️ system ---
    L.append("ℹ️ SYSTEM")
    eng = dict(con.execute("SELECT key, value FROM settings WHERE key LIKE 'engine%'").fetchall())
    exec_en = dict(con.execute("SELECT key, value FROM settings WHERE key IN ('exec_enabled','exec_lock','exec_fail_streak','exec_daily_max')").fetchall())
    L.append(f"• Engine: {'OFF' if eng.get('engine_enabled') != '1' else eng.get('engine_mode', '?') + ' running'}")
    streak = exec_en.get("exec_fail_streak") or "0"
    lock = exec_en.get("exec_lock") or "0"
    lock_txt = ""
    try:
        lf = float(lock)
        if lf and (datetime.now().timestamp() - lf) < 900:
            lock_txt = " · 🔒 lock active"
    except (TypeError, ValueError):
        pass
    L.append(f"• Executor: {'ON' if exec_en.get('exec_enabled') == '1' else 'OFF'} · max {exec_en.get('exec_daily_max', '?')}/day · streak {streak}{lock_txt}")

    # --- job health (merged from hat-digest) ---
    dead, never, fails = job_health(con, now_utc)
    alerts = []
    try:
        # Only the last 24 hours of alerts: an old poll alert (e.g. "userbot not logged in"
        # 27 Nov) is no longer valid but has acked=0 → it used to appear in every digest
        # forever. Alerts older than 24h stay in the DB for audit, just not spammed.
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
        L.append(f"🚨 job dead/stale ({len(dead)}): " + " · ".join(dead))
    else:
        L.append("✅ every job is alive on schedule")
    if fails:
        L.append(f"🟠 job ran but failed: {' · '.join(fails)}")
    if never:
        L.append(f"⚪ never reported: {' · '.join(never)}")
    if alerts:
        L.append("")
        L.append("⚠️ Alerts not acked:")
        for lvl, m in alerts:
            L.append(f"• [{lvl}] {str(m)[:100]}")

    TEXT = "\n".join(L)

    # send via the tracker bot (Universe group thread 9)
    # HAT_DIGEST_DRY=1 / `--dry` → print only, don't send, DON'T mark healthy.
    # F0-E: the health marker used to be written BEFORE the send attempt, so a digest
    # that failed to send still reported "ok" to heartbeat.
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
        print(f"(fallback: group send failed — {type(e).__name__}: {e})")
        print(TEXT)
        return 1  # send failure = failure, don't mark healthy

    # health marker — only after a SUCCESSFUL send
    try:
        w = sqlite3.connect(DB, timeout=10)
        w.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('job_ok:digest',?)",
                  (datetime.now(timezone.utc).isoformat(),))
        w.commit()
        w.close()
    except Exception:
        pass
    return 0  # sent — silent


if __name__ == "__main__":
    sys.exit(main())
