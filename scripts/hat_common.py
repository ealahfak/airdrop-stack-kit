#!/usr/bin/python3
"""hat-* job health — one place (P1-16).

Every cron script writes job_ok:<job> when healthy, job_fail:<job> when it fails.
The digest & heartbeat read these keys; the timestamp age = proof the job really ran.

F0-B (30 Nov): MAX_AGE_MIN moved here so heartbeat and digest share
ONE table. Heartbeat used to hardcode 2 jobs (poll, retention) while the digest had
12 — 10 jobs could die silently with no alarm.
"""
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

# Absolute from the file's location, not cwd: this script is called from cron (repo cwd) AND
# from scripts/ (gate matcher) — a relative default makes it crash in the wrong cwd.
DB = os.environ.get("HAT_DB") or str(Path(__file__).resolve().parent.parent / "data/airdrop.db")

# Stale-job threshold per job (minutes). Value = ~2-3x its cron interval, so one
# missed run doesn't alarm yet but two or three missing runs do.
MAX_AGE_MIN = {
    "poll": 15,        # cron 5m
    "eval": 45,        # 15m
    "exec": 45,        # 15m
    "enrich": 90,      # 30m
    "research": 90,    # 30m
    "missions": 180,   # 60m
    "probe": 360,      # 120m
    "updates": 1440,   # 720m
    "retensi": 1560,   # daily 04:00
    "backup": 1560,    # daily 03:00
    "heartbeat": 45,   # 15m
    "digest": 1560,    # daily 08:00
    "botpoll": 15,     # poller bot (approve via TG)
    # 1 Dec: these three jobs were cron-scheduled but never reported → they could die
    # outright with no alarm. Now all three write job_ok:* at the end of the run.
    "sync": 400,              # hat-sync: cron 0 */6 * * * (6 hours) → 2-3x interval
    # 1 Dec: hat-cron-sync is scheduled `0 6 * * *` (DAILY) but its threshold used
    # hat-sync's 400m → a false alarm every day between 06:00 and ~12:40 WIB.
    # Daily threshold, same class as backup/retention/digest.
    "cron-sync": 1560,
    "snapshot-imported": 10080,  # weekly
    "llm-models": 1080,        # model catalog: cron 0 */6 (6 hours) → 3x interval
}


def mark(job: str, ok: bool, note: str = "") -> None:
    pair = [
        (f"job_{'ok' if ok else 'fail'}:{job}", datetime.now(timezone.utc).isoformat(timespec="seconds")),
    ]
    if note:
        pair.append((f"job_note:{job}", note[:400]))
    try:
        c = sqlite3.connect(DB, timeout=10)
        c.executemany(
            "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            pair,
        )
        c.commit()
        c.close()
    except Exception as e:  # noqa: BLE001 — never let bookkeeping fail the job
        print(f"mark({job}) failed: {type(e).__name__}: {e}", file=sys.stderr)


def parse_ts(val):
    """job_ok/job_fail timestamp → aware datetime. None when unparseable.

    Three formats live side by side: ISO 'Z', ISO '+00:00', and 'YYYY-MM-DD HH:MM:SS'.
    """
    if val is None:
        return None
    s = str(val).strip().replace("Z", "+00:00")
    try:
        ts = datetime.fromisoformat(s)
    except ValueError:
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


def job_health(con, now_utc):
    """Per-job health from job_ok:*/job_fail:* (P1-16).

    The NEWEST timestamp wins; a fail is only reported when the failure is
    younger than the last success. Return (dead, never, fails).
    """
    ok_at, fail_at = {}, {}
    rows = con.execute(
        "SELECT key, value FROM settings WHERE key LIKE 'job_ok:%' OR key LIKE 'job_fail:%'"
    ).fetchall()
    for key, val in rows:
        kind, _, job = key.partition(":")
        ts = parse_ts(val)
        if ts is None:
            continue
        (ok_at if kind == "job_ok" else fail_at)[job] = ts

    dead, never, fails = [], [], []
    for job, limit in MAX_AGE_MIN.items():
        o, f = ok_at.get(job), fail_at.get(job)
        if o is None and f is None:
            never.append(job)
            continue
        newest = max([t for t in (o, f) if t is not None])
        age = (now_utc - newest).total_seconds() / 60
        if age > limit:
            dead.append(f"{job} ({int(age)}m > {limit}m)")
        elif f is not None and (o is None or f > o):
            fails.append(job)
    return dead, never, fails


# ---------- SSRF guard for URLs that come from outside (card/channel links) ----------
def url_public(url: str) -> tuple[bool, str]:
    """True when the http(s) URL points at a public host.

    `check_page`/`_http_ok` use URLs from cards (Telegram channel links = not
    trusted). Without this check the host could be told to shoot itself
    (127.0.0.1:3112, 169.254.169.254, etc.) — P1 audit 16 Dec.
    Deliberate override for local tests: HAT_ALLOW_PRIVATE_URL=1.

    shortcut: the hostname is resolved here and urllib resolves it again (DNS
    rebinding is still possible); fine as a pre-flight check, not full defense.
    """
    if os.environ.get("HAT_ALLOW_PRIVATE_URL") == "1":
        return True, ""
    import ipaddress
    import socket
    from urllib.parse import urlparse

    u = urlparse((url or "").strip())
    if u.scheme not in ("http", "https"):
        return False, f"scheme '{u.scheme or '-'}' not allowed"
    host = (u.hostname or "").lower()
    if not host:
        return False, "URL has no host"
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError as e:
        return False, f"host does not resolve ({type(e).__name__})"
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:
            continue
        if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
                or ip.is_multicast or ip.is_unspecified):
            return False, f"internal/private host ({ip})"
    return True, ""
