#!/usr/bin/python3
"""Kesehatan job hat-* — satu tempat (P1-16).

Setiap skrip cron menulis job_ok:<job> saat sehat, job_fail:<job> saat gagal.
Digest & heartbeat membaca key ini; umur timestamp = bukti job benar-benar jalan.

F0-B (30 Nov): MAX_AGE_MIN pindah ke sini supaya heartbeat dan digest memakai
SATU tabel. Dulu heartbeat hardcode 2 job (poll, retensi) sementara digest punya
12 — 10 job bisa mati senyap tanpa alarm.
"""
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

# Absolut dari lokasi file, bukan cwd: script ini dipanggil dari cron (cwd repo) DAN
# dari scripts/ (matcher gate) — default relatif membuatnya crash di cwd yang salah.
DB = os.environ.get("HAT_DB") or str(Path(__file__).resolve().parent.parent / "data/airdrop.db")

# Ambang "job basi" per job (menit). Nilai = ~2-3x interval cron-nya, supaya satu
# run yang kelewat belum memicu alarm tapi dua-tiga run hilang sudah.
MAX_AGE_MIN = {
    "poll": 15,        # cron 5m
    "eval": 45,        # 15m
    "exec": 45,        # 15m
    "enrich": 90,      # 30m
    "research": 90,    # 30m
    "missions": 180,   # 60m
    "probe": 360,      # 120m
    "updates": 1440,   # 720m
    "retensi": 1560,   # harian 04:00
    "backup": 1560,    # harian 03:00
    "heartbeat": 45,   # 15m
    "digest": 1560,    # harian 08:00
    "botpoll": 15,     # poller bot (approve via TG)
    # 1 Des: tiga job ini dijadwalkan cron tapi tidak pernah melapor → bisa mati
    # total tanpa alarm. Sekarang ketiganya menulis job_ok:* di akhir run.
    "sync": 400,              # hat-sync: cron 0 */6 * * * (6 jam) → 2-3x interval
    # 1 Des: hat-cron-sync dijadwalkan `0 6 * * *` (HARIAN) tapi ambangnya ikut
    # 400m milik hat-sync → alarm palsu tiap hari antara 06:00 dan ~12:40 WIB.
    # Ambang harian, sama kelas dengan backup/retensi/digest.
    "cron-sync": 1560,
    "snapshot-imported": 10080,  # mingguan
    "llm-models": 1080,        # katalog model: cron 0 */6 (6 jam) → 3x interval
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
    except Exception as e:  # noqa: BLE001 — jangan pernah bikin job gagal gara-gara pencatatan
        print(f"mark({job}) gagal: {type(e).__name__}: {e}", file=sys.stderr)


def parse_ts(val):
    """Timestamp job_ok/job_fail → datetime aware. None kalau tak terbaca.

    Tiga format hidup berdampingan: ISO 'Z', ISO '+00:00', dan 'YYYY-MM-DD HH:MM:SS'.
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
    """Kesehatan per-job dari job_ok:*/job_fail:* (P1-16).

    Yang menang = timestamp TERBARU; fail hanya dilaporkan kalau kegagalannya
    lebih muda dari sukses terakhir. Return (dead, never, fails).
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


# ---------- SSRF guard untuk URL yang datang dari luar (link kartu/channel) ----------
def url_public(url: str) -> tuple[bool, str]:
    """True kalau URL http(s) menuju host publik.

    `check_page`/`_http_ok` memakai URL dari kartu (link channel Telegram = tidak
    dipercaya). Tanpa cek ini host bisa disuruh menembak dirinya sendiri
    (127.0.0.1:3112, 169.254.169.254, dsb) — P1 audit 16 Des.
    Override sadar untuk uji lokal: HAT_ALLOW_PRIVATE_URL=1.

    shortcut: hostname di-resolve di sini lalu urllib resolve lagi (DNS rebinding
    masih mungkin); cukup untuk cek pra-terbang, bukan pertahanan penuh.
    """
    if os.environ.get("HAT_ALLOW_PRIVATE_URL") == "1":
        return True, ""
    import ipaddress
    import socket
    from urllib.parse import urlparse

    u = urlparse((url or "").strip())
    if u.scheme not in ("http", "https"):
        return False, f"skema '{u.scheme or '-'}' tidak diizinkan"
    host = (u.hostname or "").lower()
    if not host:
        return False, "URL tanpa host"
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError as e:
        return False, f"host tidak resolve ({type(e).__name__})"
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:
            continue
        if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
                or ip.is_multicast or ip.is_unspecified):
            return False, f"host internal/privat ({ip})"
    return True, ""
