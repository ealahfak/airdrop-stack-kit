#!/usr/bin/python3
"""Heartbeat hermes-airdrop-tracker — alarm-first (K3).
Healthy -> exit 0, empty output (cron silent, nothing delivered).
Anomaly -> exit 1, ALARM lines printed -> cron delivers to telegram.
--test  -> force a test alarm (proves the delivery path).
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
pending_marks = []  # gate_notified:<id> rows to write once the alarm has been delivered

def now_utc(): return datetime.now(timezone.utc)

def check_service():
    r = subprocess.run(["systemctl", "--user", "is-active", UNIT], capture_output=True, text=True)
    if r.stdout.strip() != "active":
        alarms.append(f"🚨 service {UNIT} = {r.stdout.strip() or '??'} (must be active)")

def check_health():
    try:
        code = urllib.request.urlopen("http://127.0.0.1:3112/api/health", timeout=10).status
        if code != 200:
            alarms.append(f"🚨 /api/health = {code} (must be 200)")
    except Exception as e:
        alarms.append(f"🚨 /api/health unreachable: {type(e).__name__}")

def check_db():
    try:
        c = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
        if c.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            alarms.append("🚨 DB integrity_check != ok")
        c.close()
    except Exception as e:
        alarms.append(f"🚨 DB unreadable: {type(e).__name__}")

def check_jobs():
    """Every hat-* job (F0-B 30 Nov).

    This function used to guard only `poll` + `retensi` with hardcoded thresholds,
    while the other 11 jobs could die outright without a single alarm line. Now it
    uses hat_common.job_health — the SAME threshold table as the digest.
    """
    try:
        c = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
        dead, never, fails = job_health(c, now_utc())
        c.close()
    except Exception as e:
        alarms.append(f"🚨 job_health could not be read: {type(e).__name__}")
        return
    if dead:
        alarms.append("🚨 job STALE: " + ", ".join(dead))
    if never:
        alarms.append("🚨 job never reported: " + ", ".join(never))
    if fails:
        alarms.append("🟠 job failed last: " + ", ".join(fails))

def check_botpoll():
    """Approval gate via the tracker bot — if the poller dies, `approve` from TG goes silent."""
    try:
        c = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
        v = c.execute("SELECT value FROM settings WHERE key='job_ok:botpoll'").fetchone()
        c.close()
    except Exception:
        return
    if v is None:
        alarms.append("🟠 job botpoll NEVER reported (approve via TG unproven)")
        return
    try:
        age_m = (now_utc() - datetime.fromisoformat(str(v[0]).replace("Z", "+00:00"))).total_seconds() / 60
    except ValueError:
        return
    if age_m > 15:
        alarms.append(f"🚨 botpoll frozen {age_m:.0f} minutes — approve/stop commands from Telegram are NOT being read")

def check_llm():
    """LLM breaker (F9b 1 Dec). Every LLM lane (eval/missions/research/updates/
    enrich) stops trying once the breaker is >= 10 AND still `return 0`, so
    `job_ok` keeps getting marked healthy — the old heartbeat was completely blind
    to a dead LLM lane. There is a single provider now (provider-b), so this is the
    most likely failure path. Deduped to 6 hours so it does not spam every 15 minutes.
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
        return  # the LLM lane is deliberately off — not an alarm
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
                return  # already notified <6 hours ago
        alarms.append(
            f"🚨 LLM BREAKER TRIP {n}/10 — every LLM lane STOPPED trying "
            f"(eval/missions/research/updates/enrich). Provider: "
            f"{_setting('llm_provider')}/{_setting('llm_model')}. "
            f"Swap the model in Settings or reset the breaker."
        )
        pending_marks.append("llm_alarm_sent")
    else:
        alarms.append(f"🟠 LLM breaker {n}/10 — consecutive failures, the lane is still trying")


def _setting(key):
    try:
        c = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
        r = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        c.close()
        return r[0] if r else "?"
    except Exception:
        return "?"


def _literals(path, n=4, min_len=12):
    """Take a CONTENT fingerprint from the source file — to prove the build contains its code.

    Not mtime (it changes on checkout/touch with identical contents), not an
    identifier name (minified away), not a comment (stripped by the bundler).

    MANDATORY order: strip comments → collect import specifiers → extract
    literals → FILTER → only then sample. Sampling before filtering used to pick
    code fragments that were later rejected, so changes at the end of a file were
    never represented and mutants slipped through.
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
        if bersih.count(l) > 1:      # appears >1x → could come from somewhere else
            continue
        uniq.append(l)

    if len(uniq) <= n:
        return uniq
    idx = sorted({int(i * (len(uniq) - 1) / (n - 1)) for i in range(n)})
    return [uniq[i] for i in idx]


def _in_build(project, sidik):
    """True when EVERY fingerprint is found in the build artifact. None = cannot be judged."""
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
    """Stale build = the service runs OLD code without a single alarm.

    AUDIT 1 Dec: the mtime-only version accused a build whose contents were ALREADY
    correct (3 files reported stale while `git diff HEAD` was empty and their SQL
    literal appeared 4x in .next/server). Mtime only TRIGGERS the check; the verdict
    comes from CONTENT.
    """
    project = Path(project or PROJECT)
    build = project / ".next/BUILD_ID"
    if not build.exists():
        alarms.append("🚨 .next/BUILD_ID missing — the service has no build")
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
                # 30 s window (was 120): enough to absorb the build race, but an
                # edit landing <2 minutes after the build no longer slips by silently.
                # Gate F0-I sets the probe mtime to BUILD_ID + 31 so its negative test
                # is deterministic (used to be flaky: a run <120 s after
                # the build was always "SILENT" → false red gate after every deploy).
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
            f"🚨 STALE build: the content of {', '.join(basi[:3])} is NOT in the build artifact "
            f"— the service is running old code (run: npx next build && "
            f"systemctl --user restart {UNIT})")


def check_disk():
    du = shutil.disk_usage("/")
    pct = round(du.used / du.total * 100, 1)
    if pct > 85:
        alarms.append(f"🚨 root disk {pct}% used")

def check_exec():
    """P1-2: the executor lane must be watched too — heartbeat used to know only service+DB."""
    c = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    get = lambda k: (c.execute("SELECT value FROM settings WHERE key=?", (k,)).fetchone() or [None])[0]
    enabled = get("exec_enabled")
    streak = get("exec_fail_streak")
    lock = get("exec_lock")
    last = c.execute("SELECT at FROM exec_events ORDER BY id DESC LIMIT 1").fetchone()
    c.close()
    if enabled == "1":
        # Empty queue = hat-exec exits silently at gate 6 (zero events) — that is HEALTHY,
        # not frozen. A freeze alarm is only valid when acc cards are waiting.
        c2 = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
        acc = c2.execute("SELECT COUNT(*) FROM opportunities WHERE status='acc'").fetchone()[0]
        c2.close()
        if acc == 0:
            pass  # no pending work — silence is the correct answer
        elif last is None:
            alarms.append(f"🚨 exec_enabled=1, {acc} acc cards, but exec_events is EMPTY (the lane never ran)")
        else:
            age_m = (now_utc() - datetime.fromisoformat(last[0].replace("Z", "+00:00"))).total_seconds() / 60
            if age_m > 90:
                alarms.append(f"🚨 executor frozen {age_m:.0f} minutes (cron 15m, must be <90m)")
    try:
        if streak and int(streak) >= 3:
            alarms.append(f"🟠 exec_fail_streak={streak} (3+ consecutive failures)")
    except ValueError:
        alarms.append(f"🟠 exec_fail_streak is not a number: {streak!r}")
    if lock:
        try:
            lk = float(lock)
            left = lk - now_utc().timestamp()
            if left > 3600:
                alarms.append(f"🟠 exec_lock stuck {left/60:.0f} minutes into the future — the executor is locked")
        except ValueError:
            pass
    try:
        c = sqlite3.connect("file:./data/aa-home/data/state.sqlite3?mode=ro", uri=True)
        rows = c.execute("SELECT id, kind, summary, created_at FROM gates WHERE status='pending' ORDER BY id").fetchall()
        c.close()
        # F0-C (30 Nov): dedup. The same gate used to be printed every 15 minutes —
        # 50 output files/day with identical content, real alarms drowned out.
        # Now: once per gate, then re-escalate every 24 hours.
        seen = {}
        try:
            m = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
            for k, v in m.execute("SELECT key, value FROM settings WHERE key LIKE 'gate_notified:%'").fetchall():
                seen[k.split(":", 1)[1]] = v
            m.close()
        except Exception:
            pass
        for gid, kind, summary, created in rows:
            # F0-C2 (30 Nov): use parse_ts, not raw fromisoformat.
            # `gates.created_at` can be written without a zone (SQLite datetime('now'));
            # fromisoformat returns a NAIVE datetime → `now_utc() - naive`
            # raises TypeError, not ValueError, so the old handler let it through
            # to the function-level `except Exception: pass` = EVERY gate silent.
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
                    continue  # already notified <24 hours ago
            alarms.append(f"🔐 gate #{gid} pending {age/60:.0f}h: {kind} — {(summary or '')[:80]}")
            pending_marks.append(f"gate_notified:{gid}")
    except Exception:
        pass  # agent DB absent = not heartbeat's business


def _mark_gates_sent():
    """Record which gates have been notified (24 hour dedup)."""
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
        print(f"(gate_notified write failed: {type(e).__name__})")


if "--test" in sys.argv:
    alarms.append("🔔 TEST ALARM — the heartbeat→Telegram path is PROVEN. Ignore.")
else:
    for f in (check_service, check_health, check_db, check_jobs, check_exec, check_botpoll, check_llm, check_disk, check_build):
        f()

if "--no-send" in sys.argv:
    # Test mode: NEVER send, NEVER write anything. This guard used to be
    # `if alarms and ...` — a test run that happened to be HEALTHY fell through to the
    # production path and really did send to the operator group (proven 1 Dec: a gate F
    # mutant sent the test alarm to the Universe group). The test-mode guard must not
    # depend on the check results.
    if alarms:
        print("\n".join(alarms) + f"\n— heartbeat {now_utc().strftime('%Y-%m-%d %H:%MZ')}")
        sys.exit(1)
    sys.exit(0)

if alarms:
    # Ops A — send via the tracker bot to the Universe group thread 9 (fallback: cron stdout).
    # F0-C: when the bot send SUCCEEDS, stdout is left EMPTY. Alarms used to be printed
    # and then exit 0, so cron delivered the same text too → every alarm arrived 2x.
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
        from hat_common import mark; mark("heartbeat", True, f"{len(alarms)} alarms delivered")
        sys.exit(0)  # delivered via the tracker bot — empty stdout, Hermes stays silent
    except Exception as e:
        print(body)
        print(f"(fallback: group send failed — {type(e).__name__})")
    sys.exit(1)

# healthy: silent, but still report healthy so the digest knows heartbeat is alive.
try:
    from hat_common import mark as _mark; _mark("heartbeat", True, "healthy")
except Exception:
    pass
sys.exit(0)
