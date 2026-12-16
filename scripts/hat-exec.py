#!/usr/bin/env python3
"""hat-exec — F5b executor cron (rebuild-final 26 Nov; gabungan versi arsip + rebuild).

Membaca kartu status='acc' → cocokkan host vs template aa (by domain) →
aa quest import + run → parse envelope + exit code → exec_events + tulis balik kartu.
Sunyi kecuali: ✅ sukses dan 🚨 alarm (cron no-agent deliver stdout).

Env override (uji): HAT_DB, HAT_QUEST_DIR, HAT_AA_BIN, HAT_PROOF_DIR, HAT_KILL.
"""
import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

HOME = Path.home()
_REPO = Path(__file__).resolve().parent.parent
_AGENT = Path(os.environ.get("HAT_AA_CWD") or (_REPO / "agent"))
if not (_AGENT / "aa").is_dir():  # standalone: agent tidak di dalam repo
    _AGENT = Path(os.environ.get("HAT_AA_CWD", "vendor/airdrop-agent"))
AA_HOME = os.environ.get("HAT_AA_HOME") or (
    str(_REPO / "data/aa-home") if (_REPO / "data/aa-home").is_dir()
    else str(HOME / ".airdrop-agent"))
_AA_VENV = _AGENT / ".venv/bin/aa"
AA_BIN = os.environ.get("HAT_AA_BIN", str(_AA_VENV) if _AA_VENV.exists() else "aa")
# Engine Camoufox butuh venv sendiri (playwright 1.62); template memilih via `engine:`.
_AA_CF = _AGENT / ".venv-cf/bin/python"
AA_CF_BIN = os.environ.get("HAT_AA_CF_BIN", str(_AA_CF) if _AA_CF.exists() else "python3")
PROOF_DIR = Path(os.environ.get("HAT_PROOF_DIR", str(Path(AA_HOME) / "proofs")))
KILL_FILE = Path(os.environ.get("HAT_KILL", str(Path(AA_HOME) / "KILL")))
QUEST_DIR = Path(os.environ.get("HAT_QUEST_DIR", str(Path(AA_HOME) / "quests")))
DB_PATH = os.environ.get("HAT_DB") or str(_REPO / "data/airdrop.db")
PROGRESS_ROOT = Path(os.environ.get("HAT_PROGRESS_DIR")
                     or os.environ.get("AA_PROGRESS_DIR")
                     or str(Path(AA_HOME) / "runs"))

EXCLUDED_TEMPLATES = {"sepolia-daily", "discord-role", "galxe-daily"}
MAX_PER_RUN = 1        # serial ketat: satu kartu per tick
LOCK_TTL = 1800        # 30 menit — harus > RUN_TIMEOUT, kalau tidak runner lain mencuri lock di tengah run
RUN_TIMEOUT = 1200     # 20 menit: template 600 + poll konfirmasi 450 + slack 150 (LOCK_TTL 1800 masih di atas)
ATTEMPT_HOLD = 45 * 60  # kartu harian: tahan 45 mnt setelah percobaan GAGAL (cegah tx dobel)
PROBE_TIMEOUT = 90     # preflight saja: jangan pernah pakai budget penuh
STREAK_PARK = 3
STREAK_PARK_TTL = 2 * 3600  # parkir global kedaluwarsa 2 jam — 1 template rusak tidak boleh membekukan semua kartu selamanya
PARK_RECHECK = 6 * 3600   # template diparkir dicek ulang tiap 6 jam (pulih otomatis kalau halaman sehat)
EVENT_KINDS = ("start", "step", "done", "fail", "gate", "park", "kill", "notice")


def _dotenv_get(path: Path, key: str) -> str:
    """Nilai KEY dari file .env, tanpa menyentuh os.environ."""
    try:
        for line in path.read_text().splitlines():
            line = line.strip()
            if line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == key:
                return v.strip().strip('"').strip("'")
    except OSError:
        return ""
    return ""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()

def parse_dt(s) -> datetime | None:
    """ISO dari DB bisa naive (mis. datetime('now') SQLite) — paksa UTC supaya
    perbandingan dengan datetime.now(timezone.utc) tidak melempar TypeError."""
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def wib_day_window(now: datetime | None = None) -> tuple[str, str]:
    """Batas window satu hari WIB (00:00–24:00 +07:00) sebagai instant UTC ISO.

    JANGAN banding prefix string pada kolom timestamp: `updated_at` menyimpan UTC,
    jadi `LIKE '2026-11-29%'` melewatkan kartu 29 Nov 00:30 WIB (28 Nov 17:30Z) dan
    `LIKE '2026-11-28%'` memasukkannya ke hari yang salah. SQLite `date(x,'utc')`
    juga tidak bisa diandalkan (tergantung TZ proses). Window + julianday menghormati
    offset eksplisit di nilai → satu-satunya jalur benar.
    """
    now = now or datetime.now(timezone.utc)
    wib = now.astimezone(timezone(timedelta(hours=7)))
    start = wib.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1)
    return (start.astimezone(timezone.utc).isoformat(),
            end.astimezone(timezone.utc).isoformat())


ENV_PREFIXES = ("testnet.", "devnet.", "staging.", "sepolia.")
SUBDOMAIN_NOISE = ("www.", "app.", "dapp.")


def host_of(url: str) -> str:
    """Hostname penuh (tanpa www/app/dapp), TANPA membuang prefix env.

    Dulu fungsi ini juga membuang `testnet.`/`devnet.` → `testnet.polyester.com`
    dan `polyester.com` jadi string yang sama, sehingga kartu MAINNET cocok ke
    template TESTNET (dan sebaliknya) — arah eksekusi bisa tertukar. Env sekarang
    jadi dimensi terpisah lewat `env_of()`.
    """
    h = (urlparse(url).hostname or "").lower()
    for p in SUBDOMAIN_NOISE:
        if h.startswith(p):
            h = h[len(p):]
    return h


def env_of(host: str) -> str:
    """'testnet' | 'devnet' | 'staging' | 'sepolia' | 'mainnet' dari label hostname.

    Label dicari di mana pun, bukan hanya di depan: `foo.testnet.polyester.com`
    juga testnet. Cek prefix saja membuat host seperti itu dianggap mainnet.
    """
    labels = (host or "").split(".")
    for name in ("testnet", "devnet", "staging", "sepolia"):
        if name in labels:
            return name
    return "mainnet"


def base_host(host: str) -> str:
    """Hostname tanpa label env — dipakai untuk mencocokkan domain yang sama."""
    labels = [x for x in (host or "").split(".") if x not in ("testnet", "devnet", "staging", "sepolia")]
    return ".".join(labels)


# Kartu one-shot tidak pernah berulang walau template salah set `daily: true`.
# Kejadian 13 Des: quantomgrid whitelist ber-daily → diulang tiap 24 jam selamanya.
ONE_SHOT_KEYS = ("whitelist", "waitlist", "free mint", "freemint", "mint", "airdrop claim",
                 "referral", "signup", "sign up", "snapshot", "one-time", "sekali")


def _is_repeatable(tpl: dict, card_name: str) -> bool:
    if not tpl.get("daily"):
        return False
    nm = (card_name or "").lower()
    return not any(k in nm for k in ONE_SHOT_KEYS)


def load_templates() -> list:
    out = []
    for p in sorted(QUEST_DIR.glob("*.yaml")):
        # glob ikut memuat file .bak/.dot (bukan cuma template hidup) — file backup
        # lama berisi verify URL bikin log "DITOLAK" ganda + template hidup tertutupi
        if p.name.startswith(".") or ".bak" in p.name:
            continue
        try:
            txt = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        # Kutip YAML wajib dibuang: builder menulis url: "https://..." → regex lama
        # menangkap tanda kutipnya, startswith("http") False, template dianggap
        # tidak ada ("nol template cocok", kartu 217 8 Des). Idem id: "x".
        m = re.search(r"^id:\s*[\"\']?([^\"\'\s]+)", txt, re.M)
        qid = m.group(1) if m else p.stem
        m = re.search(r"^url:\s*[\"\']?([^\"\'\s]+)", txt, re.M)
        url = m.group(1) if m else ""
        # engine per kartu (camoufox) — template lama tanpa key = chromium
        m = re.search(r"^engine:\s*[\"\']?(\w+)", txt, re.M)
        engine = m.group(1).lower() if m else "chromium"
        if qid in EXCLUDED_TEMPLATES or not url.startswith("http"):
            continue
        # Gate statis (13 Des): verify yang menyimpulkan status dari URL/path
        # menghasilkan false positive (r390/r393: halaman pindah dari /c/ dianggap
        # claimed tanpa submit). Template seperti itu tidak dimuat.
        if "location.pathname" in txt or "location.href" in txt.split("verify:")[-1]:
            print(f"[hat-exec] template {qid} DITOLAK: verify memakai URL sebagai bukti", file=sys.stderr)
            continue
        # Kartu berulang (11 Des): `daily: true` + `cooldown_hours` → kartu TETAP
        # acc setelah sukses dan baru boleh jalan lagi setelah cooldown lewat.
        # Default 24 jam; template tanpa key = satu-jalan (done setelah sukses).
        daily = bool(re.search(r"^daily:\s*(true|yes|1)\s*$", txt, re.M | re.I))
        m = re.search(r"^cooldown_hours:\s*[\"\']?(\d+)", txt, re.M)
        cooldown_h = int(m.group(1)) if m else (24 if daily else 0)
        # `daily_at: "08:00"` = jam tetap WIB, bukan interval dari run terakhir.
        m = re.search(r"^daily_at:\s*[\"\']?(\d{1,2}):(\d{2})", txt, re.M)
        daily_at = f"{int(m.group(1)):02d}:{m.group(2)}" if m else ""
        out.append({
            "id": qid, "file": str(p), "host": host_of(url), "url": url,
            "daily": daily, "cooldown_h": cooldown_h, "daily_at": daily_at,
            # Step di YAML berindentasi ("  - wallet:") — regex lama `^- wallet:`
            # tidak pernah cocok, jadi template wallet dianggap non-wallet.
            "wallet": bool(re.search(r"^\s*-\s*wallet:", txt, re.M)),
            "engine": engine,
        })
    return out


def stale_count(conn, tpl_id: str) -> int:
    row = conn.execute("SELECT value FROM settings WHERE key=?", (f"template_stale:{tpl_id}",)).fetchone()
    if not row:
        return 0
    try:
        return int((json.loads(row[0]) or {}).get("count", 0))
    except (ValueError, TypeError):
        return 0


def stale_bump(conn, tpl_id: str, payload: dict) -> int:
    """Naikkan hitungan stale; tpl diparkir setelah 3x (P1-3: dulu notice tiap 15 menit)."""
    n = stale_count(conn, tpl_id) + 1
    payload = dict(payload, count=n, at=now_iso())
    conn.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                 (f"template_stale:{tpl_id}", json.dumps(payload)))
    conn.commit()
    return n


def feedback_write(conn, tpl_id: str, payload: dict) -> None:
    """Simpan alasan gagal runtime template → dibaca builder saat rewrite.

    Pelajaran 7 Des: gagal runtime (verify unknown / exit 3 chain / preflight)
    hanya diparkir; builder tidak pernah tahu kenapa. Sekarang alasannya tersimpan
    di `tpl_feedback:<id>` dan dipakai sebagai konteks pass berikutnya.
    """
    conn.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                 (f"tpl_feedback:{tpl_id}", json.dumps(dict(payload, at=now_iso()))))
    conn.commit()


def feedback_clear(conn, tpl_id: str) -> None:
    conn.execute("DELETE FROM settings WHERE key=?", (f"tpl_feedback:{tpl_id}",))
    conn.commit()


def repeat_gate(conn, tpl: dict, card_id: int) -> tuple[bool, str]:
    """Gate kartu berulang: sukses terakhir masih di dalam cooldown → jangan jalan.

    Tanpa gate ini kartu `acc` dijalankan tiap tick 15 menit (ASCI: -2,5 token per
    tick). Cooldown dihitung dari run `done` terakhir kartu+template ini, bukan dari
    jam dinding — jadi restart/cron telat tidak memperpendek interval.
    """
    hours = int(tpl.get("cooldown_h") or 0)
    if not tpl.get("daily") or hours <= 0:
        return (True, "")
    row = conn.execute(
        "SELECT MAX(ended_at) FROM exec_runs WHERE card_id=? AND template=? AND status='done'",
        (card_id, tpl["id"])).fetchone()
    last = row[0] if row else None
    # Cadangan: _finish_run bisa gagal menutup baris (DB lock) padahal kartu sudah
    # di-update sukses. Tanpa ini cooldown hilang dan kartu langsung jalan lagi di
    # tick berikutnya (r375, 11 Des). Pakai updated_at kartu yang outcome-nya harian.
    row2 = conn.execute("SELECT updated_at FROM opportunities WHERE id=? AND status='acc' "
                        "AND outcome LIKE 'auto-exec harian%'", (card_id,)).fetchone()
    cand = [x for x in (last, row2[0] if row2 else None) if x]
    if not cand:
        # Belum pernah sukses tapi sudah pernah mencoba: tahan 45 mnt. Run yang
        # GAGAL padahal tx-nya sudah mendarat di chain dulu diulang tiap tick 15
        # mnt -> 4 pair-tx/hari (ASCI 14 Des). Tahan sebentar, jangan beku 12 jam.
        row3 = conn.execute(
            "SELECT MAX(started_at) FROM exec_runs WHERE card_id=? AND template=? AND status!='running'",
            (card_id, tpl["id"])).fetchone()
        t3 = parse_dt(row3[0]) if row3 and row3[0] else None
        if t3 and (datetime.now(timezone.utc) - t3).total_seconds() < ATTEMPT_HOLD:
            return (False, f"attempt-hold 45m (percobaan terakhir {t3.replace(tzinfo=None)})")
        return (True, "")
    stamps = sorted(x for x in (parse_dt(y) for y in cand) if x)
    if not stamps:
        return (True, "")
    t = stamps[-1]
    at = str(tpl.get("daily_at") or "")
    if at:
        # Jam tetap WIB: boleh jalan sekali per hari, setelah jam itu lewat.
        hh, mm = (int(x) for x in at.split(":"))
        now_wib = datetime.now(timezone.utc) + timedelta(hours=7)
        cutoff_wib = now_wib.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if now_wib < cutoff_wib:
            cutoff_wib -= timedelta(days=1)
        cutoff = cutoff_wib - timedelta(hours=7)
        if t >= cutoff:
            return (False, f"jadwal {at} WIB harian terpenuhi (terakhir {t.replace(tzinfo=None)})")
        return (True, "")
    left = hours * 3600 - (datetime.now(timezone.utc) - t).total_seconds()
    if left <= 0:
        return (True, "")
    return (False, f"cooldown {left / 3600:.1f}j dari {hours}j (terakhir {t.replace(tzinfo=None)})")


def notice_due(conn, key: str, hours: int = 6) -> bool:
    """True kalau notice terakhir untuk key ini > `hours` lalu (cegah spam tiap 15 menit)."""
    row = conn.execute("SELECT value FROM settings WHERE key=?", (f"notice:{key}",)).fetchone()
    if row:
        last = parse_dt(row[0])
        if last and (datetime.now(timezone.utc) - last).total_seconds() < hours * 3600:
            return False
    conn.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (f"notice:{key}", now_iso()))
    conn.commit()
    return True


# Tanda Chromium kalah melawan verifikasi bot client-side (Turnstile invisible,
# submit disabled). Kalau muncul, run diulang sekali lewat Camoufox (aturan
# operator 10 Des: "kalau chromium gagal → langsung pindah ke camoufox").
BOT_VERIFY_MARKERS = ("element is not enabled", "try verification again",
                      "verification is taking longer", "verifying your browser",
                      "cf-turnstile", "captcha not solved", "turnstile timeout")


def bot_verify_blocked(raw: str) -> bool:
    low = (raw or "").lower()
    return any(m in low for m in BOT_VERIFY_MARKERS)


def _not_verified(env) -> bool:
    d = ((env or {}).get("data") or {}) if isinstance(env, dict) else {}
    return d.get("ok") is False or d.get("verified") is False or not d


WM_BIN = os.environ.get("HAT_WM_BIN", "./vendor/wallet-management/src/wallet")

# DB state aa (gates) — dibaca read-only oleh penyapu resume-gate.
AA_STATE_DB = os.environ.get("HAT_AA_DB", str(HOME / ".airdrop-agent/data/state.sqlite3"))


def streak_expired(at_iso: str, ttl: int = STREAK_PARK_TTL,
                   now: datetime | None = None) -> bool:
    """Parkir global (streak) sudah kedaluwarsa? Garbage/hilang → True (jangan
    parkir selamanya gara-gara timestamp rusak)."""
    try:
        at = datetime.fromisoformat(str(at_iso).replace("Z", "+00:00"))
    except ValueError:
        return True
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return ((now or datetime.now(timezone.utc)) - at).total_seconds() > ttl


def resume_gate_parked(conn, aa_db: str | None = None) -> list[str]:
    """Kartu needs_operator yang diparkir GATE dan gatenya sudah tidak pending → acc.

    Approve bisa datang lewat DM bot (bot langsung resume) atau lewat CLI
    (`aa gate approve <id> <kode>`) — jalur CLI tidak menyentuh DB tracker, jadi
    tanpa penyapu ini kartu parkir selamanya (10 Des: HERD berhenti bekerja
    setelah operator approve; tidak ada proses yang tahu). Parkir captcha/OTP
    (event terakhir `park`) TIDAK disentuh — itu butuh tangan manusia.
    """
    out: list[str] = []
    rows = conn.execute(
        "SELECT id, name, links_json FROM opportunities WHERE status='needs_operator'").fetchall()
    if not rows:
        return out
    try:
        aac = sqlite3.connect(f"file:{aa_db or AA_STATE_DB}?mode=ro", uri=True, timeout=5)
    except sqlite3.Error:
        return out
    try:
        for card_id, card_name, links in rows:
            last = conn.execute("SELECT kind FROM exec_events WHERE card=? ORDER BY id DESC LIMIT 1",
                                (card_name,)).fetchone()
            if not last or last[0] != "gate":
                continue
            try:
                domains = [d for d in (host_of(u) for u in json.loads(links or "[]")) if d]
            except ValueError:
                domains = []
            if not domains:
                continue
            pending = sum(
                aac.execute("SELECT COUNT(*) FROM gates WHERE status='pending' AND payload LIKE ?",
                            (f'%"{d}"%',)).fetchone()[0]
                for d in domains)
            if pending:
                continue
            conn.execute("UPDATE opportunities SET status='acc', updated_at=? "
                         "WHERE id=? AND status='needs_operator'", (now_iso(), card_id))
            out.append(card_name)
    except sqlite3.Error:
        return out
    finally:
        aac.close()
    return out


def wm_ready(label: str = "Executor1", timeout: float = 45.0) -> tuple[bool, str]:
    """Wallet wrapper hidup? Jalur nyata F5c = CLI wrapper (keystore Foundry), BUKAN
    sign-server :8546 — server itu cuma dipakai jalur browser-inject lama. Probe TCP
    ke :8546 membuat SEMUA template wallet diparkir permanen (bug 28 Nov)."""
    if not os.path.exists(WM_BIN):
        return False, f"wrapper tidak ada: {WM_BIN}"
    try:
        r = subprocess.run([WM_BIN, "address", label], capture_output=True,
                           text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, f"wrapper timeout {timeout:.0f}s"
    out = (r.stdout or "").strip().splitlines()
    addr = out[-1].strip() if out else ""
    if r.returncode != 0 or not addr.startswith("0x"):
        return False, f"wrapper rc={r.returncode}: {(r.stderr or r.stdout or '').strip()[:160]}"
    return True, addr


def match_template(card_links: list, templates: list):
    """Cocokkan kartu ke template: domain sama DAN env sama.

    Aturan: `ch == th` atau `ch.endswith("." + th)` (subdomain searah), lalu env
    harus identik. Tanpa cek env, kartu mainnet `polyester.com` cocok ke template
    `testnet.polyester.com` (arah eksekusi tertukar). Arah sebaliknya
    (`th.endswith("." + ch)`) dibuang: template yang lebih spesifik tidak boleh
    dipakai untuk domain induk yang lebih luas.
    """
    hosts = [h for h in (host_of(u) for u in card_links if isinstance(u, str)) if h]
    for tpl in templates:
        th = tpl["host"]
        if not th:
            continue
        tpl_env = env_of(th)
        for ch in hosts:
            if not (ch == th or ch.endswith("." + th)):
                continue
            if env_of(ch) != tpl_env:
                continue  # mainnet vs testnet tidak boleh saling cocok
            return tpl
    return None


class ProgressTailer(threading.Thread):
    """Tail `progress.jsonl` aa selama run dan tulis ke `exec_steps`.

    Sumber kebenaran UI: baris file (aa menulis sinkron). Kalau proses mati,
    baris yang sudah tertulis tetap terbaca. Nol ketergantungan skema aa.
    """

    def __init__(self, hint: str, card_id: int, card_name: str, template: str, identity: str):
        super().__init__(daemon=True)
        self.hint = hint
        self.card_id = card_id
        self.card_name = card_name
        self.template = template
        self.identity = identity
        self.stop_flag = threading.Event()
        self.run_id = None
        self.error = None

    def _connect(self):
        conn = sqlite3.connect(DB_PATH, timeout=10)
        conn.execute("PRAGMA busy_timeout=10000")
        return conn

    def run(self):
        start = time.time() - 2
        path = None
        offset = 0
        try:
            while not self.stop_flag.is_set() or path is None:
                if path is None:
                    cands = []
                    if PROGRESS_ROOT.is_dir():
                        for d in PROGRESS_ROOT.iterdir():
                            try:
                                if d.is_dir() and self.hint in d.name and d.stat().st_mtime >= start:
                                    cands.append(d)
                            except OSError:
                                pass
                    if cands:
                        d = max(cands, key=lambda x: x.stat().st_mtime)
                        self.run_id = d.name
                        path = d / "progress.jsonl"
                        conn = self._connect()
                        # OR IGNORE, bukan OR REPLACE: REPLACE men-delete+insert dan
                        # menghidupkan lagi baris yang BARU SAJA ditutup finalizer
                        # (bukti 13 Des case 28: INSERT 7 ms SESUDAH event finalize →
                        # run 'running' yatim). Baris yang sudah ada = biarkan.
                        conn.execute(
                            "INSERT OR IGNORE INTO exec_runs(id,card_id,template,identity,status,started_at,steps)"
                            " VALUES(?,?,?,?,'running',?,0)",
                            (self.run_id, self.card_id, self.template, self.identity, now_iso()))
                        conn.commit(); conn.close()
                    else:
                        time.sleep(0.4)
                        continue
                try:
                    with open(path, "r", encoding="utf-8") as fh:
                        fh.seek(offset)
                        chunk = fh.read()
                        offset = fh.tell()
                except OSError:
                    chunk = ""
                if chunk:
                    conn = self._connect()
                    n = 0
                    for line in chunk.splitlines():
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            row = json.loads(line)
                        except ValueError:
                            continue
                        conn.execute(
                            "INSERT INTO exec_steps(run_id,seq,at,verb,label,ok,detail) VALUES(?,?,?,?,?,?,?)",
                            (self.run_id, int(row.get("seq") or 0), row.get("ts"), row.get("verb"),
                             row.get("label"), None if row.get("ok") is None else int(bool(row.get("ok"))),
                             str(row.get("detail") or row.get("status") or "")[:400]))
                        n += 1
                    if n:
                        conn.execute("UPDATE exec_runs SET steps=steps+? WHERE id=?", (n, self.run_id))
                    conn.commit(); conn.close()
                if self.stop_flag.is_set():
                    # baca sekali lagi untuk baris terakhir (end)
                    if path and offset:
                        break
                time.sleep(0.5)
        except Exception as e:  # noqa: BLE001 — tailer tidak boleh mematikan run
            self.error = f"{type(e).__name__}: {e}"


def _http_ok(url: str) -> bool:
    """Halaman hidup? Dipakai saat probe browser gagal (SPA/CF menggantung)."""
    import urllib.request
    # URL dari kartu/channel: blok target internal sebelum request (SSRF, P1 16 Des).
    try:
        from hat_common import url_public

        ok_url, _why = url_public(url)
    except Exception:  # noqa: BLE001 — guard hilang = jangan buka halaman
        return False
    if not ok_url:
        return False
    # UA browser: urllib default diblok Cloudflare (403) padahal curl/curl-UA 200.
    req = urllib.request.Request(url, headers={"User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0 Safari/537.36"), "Accept": "text/html,*/*"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return 200 <= r.status < 300 and len(r.read(4096)) > 200
    except Exception:  # noqa: BLE001 — gagal apa pun = tidak yakin, biarkan stale
        return False


def aa_call(args: list, engine: str = "chromium", timeout: int = RUN_TIMEOUT) -> tuple:
    """`aa <args>` → (rc, envelope_dict_or_None, raw_tail).

    engine: "camoufox" (template `engine: camoufox`) → jalankan lewat venv-cf
    (camoufox + playwright 1.62) dengan AA_BROWSER_ENGINE=camoufox.
    """
    env = dict(os.environ)
    env["AIRDROP_HOME"] = AA_HOME
    # AA_WALLET_MODE: env proses menang; kalau kosong ikut AA_HOME/.env, lalu
    # default `internal`. Dulu `setdefault(..., "wm")` memaksa jalur wrapper yang
    # TIDAK dibundle kit, jadi setiap operasi wallet fail-closed (audit 16 Des, P0 #6).
    if not (env.get("AA_WALLET_MODE") or "").strip():
        env["AA_WALLET_MODE"] = _dotenv_get(Path(AA_HOME) / ".env", "AA_WALLET_MODE") or "internal"
    env.setdefault("DISPLAY", ":99")  # aa headful (Xvfb :99) — tanpa ini browser gagal launch
    env.setdefault("AA_PROGRESS_DIR", str(PROGRESS_ROOT))
    cmd = [AA_BIN] + args
    if engine == "camoufox":
        env["AA_BROWSER_ENGINE"] = "camoufox"
        cmd = [AA_CF_BIN, "-m", "aa"] + args
    try:
        r = subprocess.run(cmd, cwd=str(_AGENT),
                           capture_output=True, text=True, timeout=timeout, env=env)
        rc, raw = r.returncode, ((r.stdout or "") + (r.stderr or ""))
    except subprocess.TimeoutExpired:
        return 3, None, f"timeout {timeout}s"
    try:
        return rc, json.loads(r.stdout), raw
    except ValueError:
        return rc, None, raw[-300:]


def aa_import(tpl) -> tuple:
    """(ok, err, rc) — True kalau terpasang (ok, atau 'quest exists' = already-imported).

    rc dikembalikan supaya pemanggil bisa menerjemahkan kontrak exit aa: `10` = butuh
    approval gate, `99` = KILL. Dulu rc ini dibuang dan import yang butuh gate jatuh
    ke rc=3 (fail biasa) → alarm salah arti, streak naik tanpa sebab.
    """
    rc, env_j, raw = aa_call(["quest", "import", tpl["file"]])
    if env_j and env_j.get("ok"):
        return True, "", rc
    err = str((env_j or {}).get("error") or raw)
    if "quest exists" in err:
        # Template diedit tapi cache aa masih versi lama: `import` menolak karena id
        # sudah ada, dan run memakai YAML lama (kejadian: step wallet tidak pernah
        # terpakai). `quest remove` MENGHAPUS file runtime, jadi salin YAML ke file
        # sementara dulu — kalau tidak, import berikutnya menunjuk file yang hilang.
        import tempfile
        src = Path(tpl["file"])
        tmpdir = Path(tempfile.mkdtemp(prefix="hat-tpl-"))
        copy = tmpdir / f"{tpl['id']}.yaml"
        if src.exists():
            copy.write_text(src.read_text())
        aa_call(["quest", "remove", tpl["id"]])
        rc2, env2, raw2 = aa_call(["quest", "import", str(copy)])
        # `quest remove` menghapus YAML di QUEST_DIR. Tanpa menulis balik, template
        # hilang dari folder dan match_template tidak menemukannya sama sekali.
        if src.exists() or copy.exists():
            target = QUEST_DIR / f"{tpl['id']}.yaml"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text((src if src.exists() else copy).read_text())
        if env2 and env2.get("ok"):
            return True, "refreshed", rc2
        err2 = str((env2 or {}).get("error") or raw2)
        if "quest exists" in err2:
            # `remove` tidak tersedia/denied (mis. stub/versi aa lain) — jangan
            # mengubah "sudah terpasang" menjadi kegagalan, itu perilaku lama.
            return True, "already-imported", rc2
        return False, f"refresh gagal rc={rc2} {err2[:160]}", rc2
    if "quest exists" in err:
        return True, "already-imported", rc
    return False, f"rc={rc} {err[:200]}", rc


def latest_proof(since_ts: float, identity: str | None = None):
    """PNG termuda setelah run mulai. Dengan `identity`: WAJIB ber-prefix identity itu.

    Tanpa fallback global (P1 audit 16 Des): dulu PNG milik identity lain dipakai
    sebagai bukti kartu ini — bukti palsu yang tidak bisa dibedakan di laporan.
    """
    best = (0.0, "")
    best_any = (0.0, "")
    try:
        for p in PROOF_DIR.glob("*.png"):
            m = p.stat().st_mtime
            if m < since_ts:
                continue
            if m > best_any[0]:
                best_any = (m, p.name)
            if identity and p.name.startswith(identity) and m > best[0]:
                best = (m, p.name)
    except OSError:
        pass
    if best[1]:
        return best[1]
    return None if identity else (best_any[1] or None)


def proof_uniq(path: str | None) -> int | None:
    """Jumlah warna unik screenshot. 1–3 = halaman kosong/about:blank; -1 = bukan
    gambar sah. Keduanya bukan bukti — gate di bawah menolaknya."""
    if not path:
        return None
    try:
        from PIL import Image  # noqa: PLC0415 — hanya dipakai saat memeriksa bukti
        im = Image.open(os.path.join(str(PROOF_DIR), path)).convert("RGB")
        cols = im.getcolors(maxcolors=200000)
        return len(cols) if cols else 200000
    except Exception:
        return -1


import shutil  # noqa: E402

AIRDROP_ROOT = os.environ.get("HAT_AIRDROP_ROOT", "./workspace")
TEMPLATE_DIR = os.environ.get("HAT_TEMPLATE_DIR", "./templates/_template")


def _slugify(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")
    return s or f"airdrop-{int(time.time())}"


def _resolve_slug(base: str, opp_id: int) -> str:
    """Folder dipakai ulang HANYA kalau meta.json tracker_project_id cocok; selain itu suffix."""
    slug = base
    for n in range(2, 100):
        meta_path = os.path.join(AIRDROP_ROOT, slug, "meta.json")
        if not os.path.exists(meta_path):
            return slug
        try:
            if json.load(open(meta_path)).get("tracker_project_id") == opp_id:
                return slug
        except Exception:
            pass
        slug = f"{base}-{n}"
    return f"{base}-{int(time.time())}"


def _ws_hint(db, card_id: int, card_name: str) -> str:
    """Path workspace project (walau belum dibuat). Dipakai custom step via HAT_WORKSPACE."""
    try:
        row = db.execute("SELECT workspace FROM projects WHERE opp_id=? AND workspace IS NOT NULL LIMIT 1",
                         (card_id,)).fetchone()
        if row and row[0]:
            return row[0]
    except Exception:  # noqa: BLE001
        pass
    return os.path.join(AIRDROP_ROOT, _resolve_slug(_slugify(card_name), card_id))


def ensure_workspace(db, opp_id: int, card_name: str):
    """Project row + folder workspace untuk kartu acc. Return (path, project_id) atau (None, None)."""
    # sudah ada project utk kartu ini?
    row = db.execute("SELECT id, workspace FROM projects WHERE opp_id=? ORDER BY id LIMIT 1", (opp_id,)).fetchone()
    if row:
        return row[1] or None, row[0]
    slug = _resolve_slug(_slugify(card_name), opp_id)
    final_dir = os.path.join(AIRDROP_ROOT, slug)
    now = now_iso()
    try:
        os.makedirs(AIRDROP_ROOT, exist_ok=True)
        if not os.path.exists(final_dir):
            tmp_dir = os.path.join(AIRDROP_ROOT, f".tmp-{slug}")
            shutil.rmtree(tmp_dir, ignore_errors=True)
            if os.path.isdir(TEMPLATE_DIR):
                shutil.copytree(TEMPLATE_DIR, tmp_dir)
            else:
                os.makedirs(tmp_dir, exist_ok=True)
            # substitusi placeholder sederhana di file teks template
            for root, _dirs, files in os.walk(tmp_dir):
                for fn in files:
                    p = os.path.join(root, fn)
                    try:
                        text = open(p, encoding="utf-8").read()
                        if "{{" in text:
                            text = (text.replace("{{NAME}}", card_name).replace("{{SLUG}}", slug)
                                        .replace("{{TYPE}}", "airdrop").replace("{{CREATED}}", now)
                                        .replace("{{NOW}}", now).replace("{{PATH}}", final_dir)
                                        .replace("{{CHAINS}}", "[]").replace("{{DEADLINE}}", ""))
                            open(p, "w", encoding="utf-8").write(text)
                    except Exception:
                        pass  # binary — skip
            os.rename(tmp_dir, final_dir)  # atomic
        meta_path = os.path.join(final_dir, "meta.json")
        meta = {}
        try:
            meta = json.load(open(meta_path))
        except Exception:
            pass
        meta["tracker_project_id"] = opp_id
        meta["name"] = card_name
        json.dump(meta, open(meta_path, "w"), indent=2)
        # Isi url+category dari kartu opportunity — dulu hardcode ''/'other' bikin
        # kartu garapan otomatis lahir tanpa link & kategori (kosong di UI).
        card = db.execute(
            "SELECT links_json, quest_type, body FROM opportunities WHERE id=?",
            (opp_id,),
        ).fetchone()
        url = ""
        category = "other"
        if card:
            links_json, quest_type, body = card[0], card[1], card[2]
            try:
                links = json.loads(links_json or "[]")
                if links:
                    url = str(links[0])
            except Exception:
                pass
            if not url and body:
                m = re.search(r"https?://\S+", body or "")
                if m:
                    url = (m.group(0) or "").rstrip(".,)])")
            category = (quest_type or "other") if quest_type else "other"
        cur = db.execute(
            "INSERT INTO projects (opp_id, name, url, category, status, created_at, updated_at, workspace) "
            "VALUES (?,?,?,?, 'active', ?, ?, ?)",
            (opp_id, card_name[:80], url[:300], category, now, now, final_dir))
        db.commit()
        return final_dir, cur.lastrowid
    except Exception as e:
        # folder gagal ≠ eksekusi gagal — lanjut tanpa workspace (pola "folder manual")
        print(f"⚠️ hat-exec: workspace gagal ({type(e).__name__}: {str(e)[:60]}) — eksekusi lanjut tanpa folder")
        return None, None


def copy_proof_to_workspace(db, opp_id: int, proof_name: str | None):
    """Salin bukti PNG ke <workspace>/artifacts/ — evidence ikut project."""
    if not proof_name:
        return None
    row = db.execute("SELECT workspace FROM projects WHERE opp_id=? ORDER BY id LIMIT 1", (opp_id,)).fetchone()
    if not row or not row[0]:
        return None
    ws = row[0]
    try:
        src = os.path.join(str(PROOF_DIR), proof_name)
        if not os.path.isfile(src):
            return None
        dest_dir = os.path.join(ws, "artifacts")
        os.makedirs(dest_dir, exist_ok=True)
        dest = os.path.join(dest_dir, proof_name)
        if not os.path.exists(dest):
            shutil.copy2(src, dest)
        return dest
    except Exception:
        return None


def close_project_if_one_shot(db, project_id: int | None) -> tuple[bool, str]:
    """Exec sukses: project yang TIDAK punya kebutuhan berulang langsung ditutup.

    Aturan operator (2 Des): "tergantung project apa yang dikerjakan — kalau tidak
    ada task/quest daily atau tx yang dibutuhkan tiap hari, berarti langsung done."
    Berulang = task freq daily/weekly ATAU task kind='cron'. Nol task berulang =
    campaign sekali jalan → project selesai, jangan menggantung di Garapan.
    Project yang bukan 'active' (arsip/done) tidak disentuh.
    """
    if not project_id:
        return (False, "nol project (workspace gagal dibuat)")
    row = db.execute("SELECT status FROM projects WHERE id=?", (project_id,)).fetchone()
    if not row:
        return (False, "project hilang")
    if str(row[0]) != "active":
        return (False, f"status project '{row[0]}' — tidak disentuh")
    n = db.execute(
        "SELECT COUNT(*) FROM tasks WHERE project_id=? "
        "AND (freq IN ('daily','weekly') OR COALESCE(kind,'manual')='cron')",
        (project_id,),
    ).fetchone()[0]
    if n:
        return (False, f"{n} task berulang — project tetap aktif")
    db.execute("UPDATE projects SET status='done', updated_at=? WHERE id=?", (now_iso(), project_id))
    return (True, "nol task berulang")


def _find_run(card_id: int, template: str, since_ts: float) -> str | None:
    """Cari run_key kalau tailer belum sempat menemukan direktori progress.

    Race nyata (run 249): run selesai sebelum tailer sempat INSERT exec_runs,
    `_finish_run(None)` jadi no-op, lalu baris run lahir belakangan dan tertinggal
    `running`. Fallback ini menutup baris yang cocok (card+template, mulai >= since).
    """
    try:
        conn = sqlite3.connect(DB_PATH, timeout=10)
        conn.execute("PRAGMA busy_timeout=5000")
        since = datetime.fromtimestamp(since_ts - 5, tz=timezone.utc).isoformat()
        row = conn.execute(
            "SELECT id FROM exec_runs WHERE card_id=? AND template=? AND status='running'"
            " AND started_at >= ? ORDER BY started_at DESC LIMIT 1", (card_id, template, since)).fetchone()
        conn.close()
        return row[0] if row else None
    except sqlite3.Error:
        return None


# Penutup baris `running` yatim kini berbasis query di `_finish_run` (tanpa state global).


def sweep_runs(older_min: int = 30) -> int:
    """Tutup run `running` yang prosesnya sudah tidak ada (mis. gateway restart).

    Baris yang masih dikerjakan proses hidup tidak disentuh: umur < older_min.
    """
    try:
        conn = sqlite3.connect(DB_PATH, timeout=10)
        conn.execute("PRAGMA busy_timeout=5000")
        n = conn.execute(
            "UPDATE exec_runs SET status='failed', verdict='failed',"
            " reason='sweep: run tanpa proses', ended_at=?"
            # datetime() di kedua sisi: started_at ditulis ISO 'T' (+00:00),
            # datetime('now') format spasi — perbandingan string mentah membuat
            # run yang nyangkut HARI INI tak pernah tersapu (hanya beda tanggal).
            " WHERE status='running' AND datetime(started_at) < datetime('now', ?)",
            (now_iso(), f"-{int(older_min)} minutes")).rowcount
        conn.commit(); conn.close()
        if n:
            print(f"[hat-exec] sweep: {n} run nyangkut ditutup")
        # Zombi AA: executor membunuh proses di tengah step, jadi AA tidak pernah
        # menutup barisnya — kartu tampak "sedang jalan" selamanya (r413/r414).
        try:
            aa = sqlite3.connect(str(Path(AA_HOME) / "data/state.sqlite3"), timeout=10)
            z = aa.execute(
                "UPDATE runs SET status='failed', ended_at=?,"
                " error='sweep: proses mati (executor timeout)'"
                " WHERE status='running' AND datetime(started_at) < datetime('now', ?)",
                (now_iso(), f"-{int(older_min)} minutes")).rowcount
            aa.commit(); aa.close()
            if z:
                print(f"[hat-exec] sweep: {z} run aa nyangkut ditutup")
        except sqlite3.Error:
            pass
        return n
    except sqlite3.Error:
        return 0


FEEDBACK_DAYS = 14


def proof_qa(shot_path: str | None) -> tuple[bool | None, str]:
    """Vision QA: screenshot bukti WAJIB menunjukkan konfirmasi sukses eksplisit.

    Bukti 8 Des (LoopLabs): kartu ditandai done padahal screenshot masih modal
    "Sign up for LOOP" dengan email kosong — verify template menganggap modal =
    selesai. Gate ini menolak bukti seperti itu; vision tak tersedia = tidak
    memblokir (None), supaya cron tidak bergantung pada satu provider.

    PRIVASI (P1 audit 16 Des): screenshot bisa memuat email/handle/saldo. Pengiriman
    ke provider LLM eksternal sekarang OPT-IN: `HAT_VISION_EXTERNAL=1`. Default mati.
    """
    if os.environ.get("HAT_NO_VISION") == "1":   # suite uji: jangan panggil jaringan
        return None, "vision dimatikan (env)"
    if os.environ.get("HAT_VISION_EXTERNAL") != "1":
        return None, "vision eksternal off — set HAT_VISION_EXTERNAL=1 untuk QA gambar"
    if not shot_path or not Path(shot_path).is_file():
        return None, "tanpa screenshot"
    try:
        import base64
        import io
        sys.path.insert(0, "./scripts")
        import provider_chain as pc  # noqa: PLC0415
        from PIL import Image  # noqa: PLC0415
        im = Image.open(shot_path).convert("RGB")
        w, h = im.size
        if w > 1024:
            im = im.resize((1024, max(1, int(h * 1024 / w))))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=72)
        data_url = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
    except Exception as e:  # noqa: BLE001
        return None, f"gambar gagal dibaca: {type(e).__name__}"
    try:
        conn = sqlite3.connect(DB_PATH, timeout=10)
        cfg = dict(conn.execute(
            "SELECT key, value FROM settings WHERE key IN "
            "('vision_enabled','vision_provider','vision_model')").fetchall())
        conn.close()
    except sqlite3.Error:
        cfg = {}
    if cfg.get("vision_enabled", "1") == "0":
        return None, "vision nonaktif"
    prov = cfg.get("vision_provider") or "provider-a"
    model = cfg.get("vision_model") or "nemotron-3.5-super-vl"
    msgs = [{"role": "user", "content": [
        {"type": "text", "text": (
            "Kamu QA bukti quest airdrop. Lihat screenshot ini. Apakah ada KONFIRMASI "
            "SUKSES yang eksplisit (mis. 'you're on the list', 'check your email', "
            "tiket/visa/claim berhasil)? Form kosong, modal pendaftaran masih terbuka, "
            "atau tombol belum ditekan = TIDAK sukses. Balas HANYA JSON: "
            '{"success": true|false, "why": "<=120 char"}')},
        {"type": "image_url", "image_url": {"url": data_url}}]}]
    errs: list = []
    try:
        txt, _used = pc.call_llm_chain(prov, model, msgs, max_tokens=120, timeout=90, errors=errs)
    except Exception as e:  # noqa: BLE001
        return None, f"vision error {type(e).__name__}"
    if not txt:
        return None, f"vision kosong {errs[:2]}"
    m = re.search(r"\{.*\}", txt, re.S)
    try:
        d = json.loads(m.group(0)) if m else {}
    except ValueError:
        return None, "jawaban bukan JSON"
    if isinstance(d.get("success"), bool):
        return d["success"], str(d.get("why") or "")[:160]
    return None, "field success tidak ada"


def feedback_prune(db, days: int = FEEDBACK_DAYS) -> int:
    """Retensi `tpl_feedback:<tpl>`: buang yang lebih tua dari `days` (maks 1x/24 jam).

    Feedback hanya konteks untuk rewrite berikutnya; setelah dua minggu ia lebih
    banyak menyesatkan (template sudah berubah) daripada menolong.
    """
    row = db.execute("SELECT value FROM settings WHERE key='tpl_feedback_pruned_at'").fetchone()
    try:
        last = float(row[0]) if row and row[0] else 0
    except (ValueError, TypeError):
        last = 0
    if time.time() - last < 86400:
        return 0
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    n = 0
    for key, val in db.execute(
            "SELECT key, value FROM settings WHERE key LIKE 'tpl_feedback:%'").fetchall():
        at = ""
        try:
            at = str((json.loads(val) or {}).get("at") or "")
        except (ValueError, TypeError):
            at = ""
        when = None
        if at:
            try:
                when = datetime.fromisoformat(at.replace("Z", "+00:00"))
            except ValueError:
                when = None
        if when is not None and when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        if when is None or when < cutoff:   # tak terbaca = sampah, buang
            db.execute("DELETE FROM settings WHERE key=?", (key,))
            n += 1
    db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('tpl_feedback_pruned_at',?)",
               (str(int(time.time())),))
    db.commit()
    if n:
        print(f"[hat-exec] prune: {n} tpl_feedback lebih tua dari {days} hari dihapus")
    return n


EXEC_STEPS_DAYS = 14


def prune_steps(db, days: int = EXEC_STEPS_DAYS) -> int:
    """Retensi exec_steps: 14 hari, maksimal sekali per 24 jam (dipanggil dari tick)."""
    row = db.execute("SELECT value FROM settings WHERE key='exec_steps_pruned_at'").fetchone()
    try:
        last = float(row[0]) if row and row[0] else 0
    except ValueError:
        last = 0
    if time.time() - last < 86400:
        return 0
    n = db.execute("DELETE FROM exec_steps WHERE datetime(at) < datetime('now', ?)",
                   (f"-{int(days)} days",)).rowcount
    db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('exec_steps_pruned_at',?)",
               (str(int(time.time())),))
    db.commit()
    if n:
        print(f"[hat-exec] prune: {n} exec_steps lebih tua dari {days} hari dihapus")
    return n


def _finish_run(run_key: str | None, status: str, verdict: str, reason: str, evidence=None,
                card: int | None = None, tpl: str | None = None, retries: int = 3) -> None:
    """Tutup baris run INI, lalu baris `running` lain untuk kartu+template yang sama.

    Race nyata (run 277, 4 Des): tailer menemukan progress dir dan INSERT baris
    'running' SESUDAH finalizer menjalankan UPDATE by id → 0 baris, baris yatim
    tertinggal 'running' (kartu sudah done). Dulu ada blok penutup "sisanya" yang
    membaca `_RUN_CTX` — variabel itu TIDAK PERNAH diisi, jadi kode mati.
    Sekarang: retry singkat (tailer flush) + penutup berbasis query, tanpa state global.
    """
    args_common = (status, verdict, (reason or "")[:300], now_iso(),
                   json.dumps(evidence, separators=(",", ":")) if evidence else None)
    try:
        conn = sqlite3.connect(DB_PATH, timeout=10)
        conn.execute("PRAGMA busy_timeout=5000")
        for _ in range(4):  # ~1.5 s total: cukup untuk tailer flush, tidak menahan run
            if not run_key:
                break
            # Guard status='running': run yang sudah ditutup manual (invalid/false_positive)
            # TIDAK boleh ditimpa oleh finalize tertunda — itu yang menghidupkan lagi
            # r390/r393 palsu (13 Des) setelah koreksi.
            n = conn.execute("UPDATE exec_runs SET status=?, verdict=?, reason=?, ended_at=?, evidence_json=?"
                             " WHERE id=? AND status='running'", (*args_common, run_key)).rowcount
            if n:
                break
            time.sleep(0.5)
        # Yatim: baris 'running' lain untuk kartu+template milik run ini. Kalau baris
        # run_key BELUM lahir (tailer telat), card/tpl dari pemanggil tetap menutupnya.
        if card is not None and tpl:
            conn.execute(
                "UPDATE exec_runs SET status=?, verdict=?, reason=?, ended_at=?"
                " WHERE status='running' AND IFNULL(id,'')<>? AND card_id=? AND template=?",
                (status, verdict, (reason or "")[:300], now_iso(), run_key or "", card, tpl))
        else:
            conn.execute(
                "UPDATE exec_runs SET status=?, verdict=?, reason=?, ended_at=?"
                " WHERE status='running' AND id<>?"
                "   AND card_id=(SELECT card_id FROM exec_runs WHERE id=?)"
                "   AND template=(SELECT template FROM exec_runs WHERE id=?)",
                (status, verdict, (reason or "")[:300], now_iso(), run_key, run_key, run_key))
        conn.commit()
        conn.close()
        return
    except sqlite3.Error:
        # Lock sesaat jangan menelan baris 'running' (terbukti 8 Des: r314 yatim,
        # event 'fail' tertulis tapi exec_runs tetap running). Retry sekali.
        if retries > 0:
            time.sleep(1.0)
            _finish_run(run_key, status, verdict, reason, evidence, card, tpl, retries - 1)
        else:
            _queue_finalize(run_key, status, verdict, reason, card, tpl)
            print(f"⚠️ _finish_run GAGAL menutup {run_key or card} ({status}) — diantrekan, "
                  f"diterapkan tick berikut", file=sys.stderr)


def _queue_finalize(run_key, status, verdict, reason, card, tpl) -> None:
    """Simpan finalize yang gagal supaya tick berikut menutupnya. Tanpa ini baris
    exec_runs tertinggal 'running' (r318 CITIZENS, r321 Mulle 9 Des)."""
    try:
        with open(FINALIZE_QUEUE, "a", encoding="utf-8") as f:
            f.write(json.dumps({"run_key": run_key, "status": status, "verdict": verdict,
                                "reason": (reason or "")[:300], "card": card, "tpl": tpl,
                                "at": now_iso()}, separators=(",", ":")) + "\n")
    except OSError:
        pass


def apply_finalize_queue() -> int:
    """Terapkan antrean finalize di awal tick. Klaim dulu (hapus file) supaya
    kegagalan baru tidak ikut terhapus — _finish_run yang gagal mengantre lagi."""
    try:
        lines = FINALIZE_QUEUE.read_text(encoding="utf-8").splitlines()
    except OSError:
        return 0
    FINALIZE_QUEUE.unlink(missing_ok=True)
    n = 0
    for line in lines:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        _finish_run(r.get("run_key"), r.get("status") or "failed", r.get("verdict") or "failed",
                    r.get("reason") or "", card=r.get("card"), tpl=r.get("tpl"), retries=1)
        n += 1
    return n


LESSON_SCRIPT = Path(__file__).resolve().parent / "hat-lesson.py"
LESSON_LOG_DIR = Path(DB_PATH).parent / "logs"
FINALIZE_QUEUE = Path(DB_PATH).parent / "finalize-queue.jsonl"


def _aa_run_id(tpl_id: str, since_ts: float) -> int | None:
    """runs.id (aa) terakhir untuk template ini sejak run mulai — bahan lesson."""
    db = os.environ.get("HAT_LESSON_AA_DB", str(Path(AA_HOME) / "data" / "state.sqlite3"))
    try:
        conn = sqlite3.connect(db, timeout=5)
        ts = datetime.fromtimestamp(since_ts - 5, timezone.utc).replace(microsecond=0).isoformat()
        row = conn.execute("SELECT id FROM runs WHERE quest_id=? AND started_at>=?"
                           " ORDER BY id DESC LIMIT 1", (tpl_id, ts)).fetchone()
        conn.close()
        return int(row[0]) if row else None
    except (sqlite3.Error, OSError, ValueError):
        return None


def _lesson_after(card_id, tpl_id: str, outcome: str, since_ts: float) -> None:
    """Writer lesson detached: exit-nya diabaikan, nol pengaruh ke verdict run."""
    if os.environ.get("HAT_LESSON", "1") == "0":
        return
    try:
        run_id = _aa_run_id(tpl_id, since_ts)
        if not run_id or not LESSON_SCRIPT.exists():
            return
        LESSON_LOG_DIR.mkdir(parents=True, exist_ok=True)
        log = open(LESSON_LOG_DIR / f"lesson-{run_id}.log", "ab")
        subprocess.Popen([sys.executable, str(LESSON_SCRIPT), "extract", "--run", str(run_id),
                          "--card", str(card_id), "--tpl", tpl_id, "--outcome", outcome],
                         stdout=log, stderr=log, start_new_session=True)
        log.close()  # anak mewarisi fd sendiri
    except Exception:  # noqa: BLE001 — isolasi: lesson tidak boleh menggagalkan run
        pass


def repeat_selftest() -> int:
    """Uji gate harian: cooldown interval + jam tetap WIB. `hat-exec.py --self-test`."""
    def mk(rows):
        c = sqlite3.connect(":memory:")
        c.execute("CREATE TABLE exec_runs(card_id INT, template TEXT, status TEXT, ended_at TEXT)")
        c.execute("CREATE TABLE opportunities(id INT, status TEXT, outcome TEXT, updated_at TEXT)")
        for r in rows:
            c.execute("INSERT INTO exec_runs VALUES(1,'t','done',?)", (r,))
        return c
    def ts(**kw):
        return (datetime.now(timezone.utc) - timedelta(**kw)).isoformat()
    daily_at = "08:00"
    now_wib = datetime.now(timezone.utc) + timedelta(hours=7)
    hh, mm = 8, 0
    cutoff = now_wib.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if now_wib < cutoff:
        cutoff -= timedelta(days=1)
    before_cut = (cutoff - timedelta(hours=1) - timedelta(hours=7)).isoformat()
    after_cut = (cutoff + timedelta(hours=1) - timedelta(hours=7)).isoformat()
    after_cut = min(after_cut, ts(hours=0)) if after_cut > ts(hours=0) else ts(hours=0)
    cases = [
        ("kosong → jalan", {}, [], True),
        ("jam tetap, sudah lewat cutoff → jalan", {"daily": True, "cooldown_h": 24, "daily_at": daily_at}, [before_cut], True),
        ("jam tetap, sudah jalan sesudah cutoff → tahan", {"daily": True, "cooldown_h": 24, "daily_at": daily_at}, [after_cut], False),
        ("cooldown 12j, 1j lalu → tahan", {"daily": True, "cooldown_h": 12, "daily_at": ""}, [ts(hours=1)], False),
        ("cooldown 12j, 13j lalu → jalan", {"daily": True, "cooldown_h": 12, "daily_at": ""}, [ts(hours=13)], True),
        ("satu-jalan (daily False) → jalan", {"daily": False, "cooldown_h": 0, "daily_at": ""}, [ts(minutes=1)], True),
    ]
    bad = 0
    for name, tpl, rows, want in cases:
        got, why = repeat_gate(mk(rows), dict(tpl, id="t"), 1)
        ok = got is want
        bad += 0 if ok else 1
        print(("PASS " if ok else "FAIL ") + name + f" → got={got} want={want} {why}")
    print(f"{len(cases)-bad}/{len(cases)} PASS")
    return 0 if bad == 0 else 1


def main() -> int:
    if "--self-test" in sys.argv[1:]:
        return repeat_selftest()
    db = sqlite3.connect(DB_PATH, timeout=15)
    db.execute("PRAGMA busy_timeout=5000")
    st = {}
    held = {"lock": False}  # True hanya kalau run ini berhasil mengklaim exec_lock

    def setting(key, default=""):
        if key not in st:
            row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
            st[key] = row[0] if row else default
        return st[key]

    def set_setting(key, value):
        st[key] = value
        db.execute("INSERT INTO settings(key, value) VALUES(?,?) "
                   "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))

    def event(kind, card, detail):
        assert kind in EVENT_KINDS, kind
        db.execute("INSERT INTO exec_events(at, kind, card, detail) VALUES(?,?,?,?)",
                   (now_iso(), kind, card, detail))

    def finish(code: int) -> int:
        # Sapu baris 'running' yatim SEBELUM keluar. Bukti 13 Des: tailer menulis
        # baris exec_runs 7 ms SESUDAH finalizer selesai (run_key sudah tak cocok)
        # -> baris 'running' abadi, kartu tampak "sedang jalan" selamanya.
        # Sweep dengan jeda: beri tailer kesempatan selesai, lalu tutup.
        try:
            # gate awal (kill/streak/quota) keluar SEBELUM `started` diisi
            try:
                base = started
            except NameError:
                base = time.time() - 300
            since = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(base - 120))
            # status ikut exit code: run yang SUKSES (kartu 20/207, 13 Des) dulu
            # ditandai 'failed' hanya karena barisnya lahir setelah finalizer —
            # kartu sudah done + proof, run tercatat gagal. rc=0 -> completed.
            sweep_status = "completed" if code == 0 else "failed"
            for _ in range(4):
                n = db.execute(
                    f"UPDATE exec_runs SET status='{sweep_status}', verdict='orphan-tailer',"
                    " reason='ditutup executor saat keluar (baris yatim tailer)', ended_at=?"
                    " WHERE status='running' AND card_id=? AND started_at>=?",
                    (now_iso(), card_id, since)).rowcount
                db.commit()
                if n == 0:
                    break
                time.sleep(0.35)
        except Exception:
            # gate awal bisa keluar sebelum `card_id` ada — jangan pernah
            # menggagalkan exit code hanya karena sweep ini (regresi suite 1-8)
            pass
        # Lock hanya dilepas kalau RUN INI yang memegangnya. Dulu `finish()` selalu
        # menulis exec_lock=0 — kalau kita kalah balapan klaim lock, kita justru
        # melepas lock milik runner lain yang sedang bekerja.
        if held["lock"]:
            set_setting("exec_lock", "0")
        db.commit()
        db.close()
        return code

    # Pemulihan SELALU jalan — sebelum gate apa pun. Dulu sweep + replay antrean
    # finalize duduk SETELAH gate 1/3, jadi saat executor diparkir (streak) atau
    # KILL, baris run yatim tidak pernah ditutup dan antrean finalize tidak pernah
    # dikuras: r337 HERD tertinggal 'running' 85 menit (10 Des).
    try:
        sweep_runs()
        if (applied := apply_finalize_queue()):
            print(f"[hat-exec] finalize antrean diterapkan: {applied}")
    except sqlite3.Error as e:
        print(f"⚠️ hat-exec: pemulihan run gagal ({type(e).__name__}: {str(e)[:60]})")

    # Gate 1 — KILL switch (paling keras)
    if KILL_FILE.exists():
        event("kill", None, f"KILL file ada ({KILL_FILE}) — eksekusi dihentikan")
        print(f"🚨 hat-exec: KILL SWITCH aktif ({KILL_FILE}) — semua eksekusi berhenti. "
              "Hapus file itu untuk lanjut.")
        return finish(1)

    # Gate 2 — executor mati
    if setting("exec_enabled") != "1":
        return finish(0)
    # Gate 3 — parkir (fail streak)
    try:
        fails = int(setting("exec_fail_streak", "0") or 0)
    except ValueError:
        fails = 0
    if fails >= STREAK_PARK:
        # Parkir global = rem darurat, bukan hukuman seumur hidup. Tanpa TTL, satu
        # template rusak membekukan SEMUA kartu selamanya tanpa suara — persis
        # keluhan "semua berhenti bekerja" (10 Des: HERD 3x unverified).
        if streak_expired(setting("exec_fail_at", "")):
            set_setting("exec_fail_streak", "0")
            event("notice", None, f"parkir streak kedaluwarsa (>{STREAK_PARK_TTL // 3600}j) — executor lanjut")
            print(f"[hat-exec] streak parkir kedaluwarsa — executor lanjut lagi")
        else:
            if notice_due(db, "streak_park", hours=1):
                print(f"🚨 hat-exec: executor PARKIR — {fails}x gagal berturut. "
                      f"Reset otomatis ≤{STREAK_PARK_TTL // 3600} jam lagi "
                      f"(atau manual: settings exec_fail_streak=0)")
            return finish(0)
    # Gate 4 — lock serial (klaim ATOMIK, sebelum kerja mahal apa pun)
    try:
        lock = float(setting("exec_lock", "0") or 0)
    except ValueError:
        lock = 0.0
    if lock and (time.time() - lock) < LOCK_TTL:
        return finish(0)
    # Klaim lock dengan UPDATE bersyarat: dua proses yang lolos gate 4 bersamaan
    # hanya satu yang menang (rowcount=1). Dulu lock ditulis SETELAH probe (bisa
    # 7 menit) → tick cron + tombol run-now bisa jalan bersamaan.
    # Baris `exec_lock` belum ada di DB baru: UPDATE bersyarat mengenai 0 baris lalu
    # terbaca "kalah balapan" → executor diam selamanya. Pastikan barisnya ada dulu.
    db.execute("INSERT OR IGNORE INTO settings(key, value) VALUES('exec_lock', '0')")
    now_ts = str(int(time.time()))
    cur = db.execute(
        "UPDATE settings SET value=? WHERE key='exec_lock' AND (value IS NULL OR value=? OR CAST(? AS REAL)-CAST(value AS REAL) >= ?)",
        (now_ts, "0", now_ts, LOCK_TTL))
    db.commit()
    if cur.rowcount == 0:
        return finish(0)  # kalah balapan — runner lain sudah memegang lock
    held["lock"] = True
    st["exec_lock"] = now_ts
    prune_steps(db)
    feedback_prune(db)
    # Penyapu approve: kartu parkir-GATE yang gatenya sudah bersih (approve lewat
    # CLI, atau approve sebelum fix DM 10 Des) kembali ke acc. Tanpa ini tidak ada
    # proses yang tahu sang operator sudah approve — kartu berhenti selamanya.
    try:
        for _name in resume_gate_parked(db):
            event("notice", _name, "resume otomatis: gate bersih → acc")
    except sqlite3.Error as e:
        print(f"⚠️ hat-exec: resume gate gagal ({type(e).__name__}: {str(e)[:60]})")
    # Gate 5 — kuota harian (hanya kartu via exec hari ini)
    try:
        daily_max = int(setting("exec_daily_max", "5") or 5)
    except ValueError:
        daily_max = 5
    win_start, win_end = wib_day_window()
    done = db.execute(
        "SELECT COUNT(*) FROM opportunities WHERE status='done' "
        "AND julianday(updated_at) >= julianday(?) AND julianday(updated_at) < julianday(?) "
        "AND json_extract(proof_json,'$.via')='exec'", (win_start, win_end)).fetchone()[0]
    card_open = done < daily_max
    # Dua lane (13 Des): 'daily' = rutin berulang, TANPA kuota; 'card' = kartu baru,
    # dibatasi exec_daily_max. Daily didahulukan, dan kartu daily yang kena cooldown
    # dilewati repeat_gate di bawah — jadi lane card tetap kebagian tick.
    queue = db.execute(
        "SELECT id, name, links_json, COALESCE(queue,'card') AS lane "
        "FROM opportunities WHERE status='acc' "
        "AND (COALESCE(queue,'card')='daily' OR ?) "
        "ORDER BY COALESCE(queue,'card')='daily' DESC, updated_at LIMIT 200",
        (1 if card_open else 0,)).fetchall()
    if not queue:
        if not card_open:
            print(f"[hat-exec] kuota kartu baru habis ({done}/{daily_max}) — lane daily kosong")
        return finish(0)
    # Gate 7 — nol template kebaca
    templates = load_templates()
    if not templates:
        print(f"🚨 hat-exec: nol template kebaca di {QUEST_DIR}")
        return finish(1)

    identity = setting("exec_identity", "executor1") or "executor1"
    # WM-1: bridge sign/tx = wrapper wallet-management (keystore Foundry + governor).
    # P1-4: jangan asumsikan hidup — probe wrapper (address executor1). Gagal = kartu
    # wallet diparkir dengan notice jujur, bukan jalan lalu nyangkut di gate.
    # Label wallet case-sensitive & beda namespace dari exec_identity (aa 'executor1'
    # vs wrapper 'Executor1') — baca dari settings, jangan hardcode.
    WM_ENABLED, wm_info = wm_ready(setting("wm_label", "Executor1") or "Executor1")
    print(f"[hat-exec] wallet wrapper: {'OK ' + wm_info if WM_ENABLED else 'GAGAL — ' + wm_info}")

    # Ambil kartu pertama yang punya template bisa-jalan (non-wallet);
    # kartu lain dapat event notice jujur, tetap di antrean.
    picked = None
    for card_id, card_name, links_json, _lane in queue:
        try:
            links = json.loads(links_json or "[]")
        except ValueError:
            links = []
        tpl = match_template(links, templates)
        if not tpl:
            if notice_due(db, f"nomatch:{card_id}"):
                event("notice", card_name, "nol template cocok (domain belum dipetakan) — tetap di antrean")
            continue
        parked = stale_count(db, tpl["id"])
        if parked >= 3:
            if notice_due(db, f"parked:{tpl['id']}"):
                event("notice", card_name, f"template {tpl['id']} diparkir ({parked}x stale) — rewrite dulu, kartu tetap antrean")
            # Parkir TIDAK BOLEH mengunci permanen. Dulu `continue` di sini berarti
            # template yang parkir tidak pernah di-preflight lagi, jadi jalur reset
            # di bawah (preflight OK → counter direset) mustahil tercapai: satu-satunya
            # jalan pulih adalah operator menghapus baris DB manual. Sekarang template
            # diparkir tetap di-preflight SEKALI per PARK_RECHECK (halaman sehat =
            # pulih otomatis); kalau masih gagal, stale_bump menaikkan hitungan.
            try:
                last = parse_dt((json.loads(setting(f"template_stale:{tpl['id']}", "{}")) or {}).get("at", ""))
            except (ValueError, TypeError):
                last = None
            if last and (datetime.now(timezone.utc) - last).total_seconds() < PARK_RECHECK:
                continue
            event("notice", card_name, f"template {tpl['id']} diparkir — cek ulang halaman (recheck)")
            picked = (card_id, card_name, tpl)
            break
        ok_rep, rep_why = repeat_gate(db, tpl, card_id)
        if not ok_rep:
            if notice_due(db, f"cooldown:{card_id}:{tpl['id']}"):
                event("notice", card_name, f"kartu harian belum jatuh tempo — {rep_why}")
            continue
        if tpl["wallet"] and not WM_ENABLED:
            if notice_due(db, f"wallet:{tpl['id']}"):
                event("notice", card_name, f"template {tpl['id']} butuh wallet — wallet wrapper gagal ({wm_info[:80]})")
            continue
        picked = (card_id, card_name, tpl)
        break

    if not picked:
        db.commit()
        return finish(0)  # semua kartu ke-block gate yang jujur (notice sudah ditulis)

    card_id, card_name, tpl = picked
    # F8 pre-flight: validasi ulang halaman target SEBELUM eksekusi (template tidak dipercaya buta)
    # Probe = penjaga, bukan pekerjaan: budget pendek (8 Des, CITIZENS menggantung
    # 420 s walau curl 200 dalam 1,2 s — 7 menit terbuang tiap tick).
    pre = aa_call(["quest", "probe", tpl["url"], "--identity", identity], timeout=PROBE_TIMEOUT)
    pre_data = (pre[1] or {}).get("data") or {} if isinstance(pre[1], dict) else {}
    pre_text = (pre_data.get("text") or "").lower()
    pre_ok = bool(pre_data) and pre_data.get("cf") in ("clear", "", None)
    if not pre_ok and _http_ok(tpl["url"]):
        # Fallback: probe browser bisa menggantung di SPA/CF; HTTP 200 = halaman hidup.
        pre_ok = True
        event("notice", card_name, f"probe gagal (timeout/CF), fallback HTTP OK — {tpl['url'][:60]}")
        db.commit()
    if not pre_ok:
        # halaman mati/CF-blocked → skip + tandai stale + notif grup (kartu tetap antrean)
        n = stale_bump(db, tpl["id"], {"url": tpl["url"], "cf": pre_data.get("cf"), "reason": "preflight gagal"})
        feedback_write(db, tpl["id"], {"kind": "preflight", "cf": pre_data.get("cf"), "url": tpl["url"]})
        if n <= 2:
            event("notice", card_name, f"template {tpl['id']} STALE {n}/3 — preflight gagal (cf={pre_data.get('cf')}) — kartu tetap antrean")
        elif n == 3:
            event("notice", card_name, f"template {tpl['id']} DIPARKIR setelah 3x stale — rewrite template, kartu tetap antrean")
        print(f"🚨 hat-exec: template {tpl['id']} basi/mati — halaman tidak siap (cf={pre_data.get('cf')}). Perlu rewrite.")
        return finish(0)
    # Preflight LULUS = rangkaian gagal berakhir. Reset counter stale.
    # Tanpa ini `template_stale` hanya pernah naik: 3 kegagalan sesaat yang
    # tersebar berhari-hari (CF challenge, halaman deploy) memarkir template
    # SELAMANYA walau halamannya sudah sehat — dan nol jalur di kode yang
    # menghapus key itu. Counter harus mengukur kegagalan BERTURUTAN.
    if stale_count(db, tpl["id"]):
        db.execute("DELETE FROM settings WHERE key=?", (f"template_stale:{tpl['id']}",))
        event("notice", card_name, f"template {tpl['id']} pulih — counter stale direset")
    event("notice", card_name, f"preflight OK — {tpl['url'][:60]}")
    # Baca ulang halaman: template tidak dipercaya buta. Kalau label tombol atau id
    # field sudah tidak ada di halaman hidup, beri tahu SEKARANG (AA tetap punya
    # jalur LLM recovery) supaya kegagalan tidak muncul tanpa sebab.
    try:
        _tt = Path(tpl["file"]).read_text(encoding="utf-8", errors="replace")
        _lbl = (re.search(r"^[ \t]*-[ \t]*click(?:_topmost|_optional)?:[ \t]*[\"']?([^\"'\n]+)", _tt, re.M) or [None, ""])[1].strip()
        _fld = (re.search(r"selector:[ \t]*[\"']?([#.\w-]+)", _tt) or [None, ""])[1].strip()
        _ids = {str(f.get("id")) for f in (pre_data.get("fields") or [])}
        if _lbl and _lbl.lower() not in pre_text:
            event("notice", card_name, f"label template '{_lbl[:40]}' tidak ada di halaman — AA cari ulang via DOM")
        if _fld.startswith("#") and _fld[1:] not in _ids:
            event("notice", card_name, f"field template {_fld} tidak ada di halaman — fill akan remap")
        db.commit()
    except Exception as e:  # noqa: BLE001 — diagnostik saja, jangan gagalkan run
        event("notice", card_name, f"preflight re-read gagal: {type(e).__name__}")
    db.commit()
    # Workspace TIDAK dibuat di sini. Dulu `ensure_workspace()` dipanggil sebelum run,
    # jadi project row + folder ./workspace/<slug> lahir walau quest
    # akhirnya blocked/parkir — folder kosong menumpuk. Sekarang dibuat hanya saat
    # ada hasil nyata (rc=0, tidak parkir), tepat sebelum proof disalin.
    db.commit()
    event("start", card_name, f"template {tpl['id']} · identity {identity}")
    db.commit()

    started = time.time()
    ok_imp, err_imp, rc_imp = aa_import(tpl)
    tailer = ProgressTailer(tpl["id"], card_id, card_name, tpl["id"], identity)
    tailer.start()
    fell_back = False  # di-set True kalau run chromium diulang via camoufox
    try:
        if ok_imp:
            _args = ["quest", "run", tpl["id"], "--identity", identity]
            _eng = str(tpl.get("engine") or "chromium")
            if _eng == "camoufox":
                _args.append("--headful")
            # Custom step baca HAT_WORKSPACE → kode project tinggal di workspace, bukan folder terpisah
            os.environ["HAT_WORKSPACE"] = _ws_hint(db, card_id, card_name)
            rc, env_j, raw = aa_call(_args, engine=_eng)
            os.environ.pop("HAT_WORKSPACE", None)
            # Fallback otomatis: Chromium headless diblokir verifikasi bot →
            # ulangi SEKALI via Camoufox; hasil Camoufox yang dipakai, jadi
            # kegagalan Chromium tidak menambah streak maupun parkir.
            if (_eng != "camoufox" and os.path.exists(AA_CF_BIN) and rc not in (10, 99)
                    and (rc != 0 or _not_verified(env_j)) and bot_verify_blocked(raw)):
                event("notice", card_name, "chromium diblokir verifikasi bot → ulang sekali via camoufox")
                db.commit()
                rc_c, env_c, raw_c = aa_call(_args + ["--headful"], engine="camoufox")
                still_blocked = (rc_c not in (10, 99) and bot_verify_blocked(raw_c)
                                 and (rc_c != 0 or _not_verified(env_c)))
                event("notice", card_name,
                      "camoufox juga kena verifikasi bot" if still_blocked
                      else f"camoufox: lanjut (rc {rc_c}) — hasil dipakai")
                rc, env_j, raw = rc_c, env_c, raw_c
                fell_back = True
        elif rc_imp == 10:
            # import pun butuh approval operator — jangan dicap "fail", teruskan exit 10
            rc, env_j, raw = 10, None, f"import butuh approval: {err_imp}"
        elif rc_imp == 99:
            rc, env_j, raw = 99, None, f"import KILL: {err_imp}"
        else:
            rc, env_j, raw = 3, None, f"import gagal: {err_imp}"
    finally:
        tailer.stop_flag.set()
        tailer.join(timeout=6)
    run_key = tailer.run_id
    if fell_back:
        # Dua run terjadi (chromium gagal + camoufox); tautkan bukti ke run Camoufox.
        run_key = _find_run(card_id, tpl["id"], started) or run_key
    # Kontrak exit aa BOCOR: `aa quest run` selalu keluar 0 walau hasilnya gagal
    # (cli.py:561 → envelope_run → emit(True, data) → EXIT_OK). Exit code saja tidak
    # cukup — WAJIB baca verdict di dalam envelope. Tiga sinyal diperiksa:
    #   data.parked   → manual step, kartu tetap antrean (parkir sah, bukan sukses)
    #   data.ok       → False = run gagal walau exit 0
    #   data.verified → True hanya kalau aa benar-benar memverifikasi hasil
    # Dulu cuma `parked` yang dibaca, jadi state `unverified`/`failed` (ok:false,
    # parked:false, exit 0) dicap `done` — kartu palsu selesai, workspace dibuat,
    # proof kosong tercatat. Terbukti di kartu #19 Polyester (gate "Verify to claim"
    # belum tuntas tapi status jadi done).
    _data = ((env_j or {}).get("data") or {}) if isinstance(env_j, dict) else {}
    parked = bool(_data.get("parked"))
    aa_ok = _data.get("ok")
    aa_verified = _data.get("verified")
    aa_state = str(_data.get("state") or "")
    aa_reason = str(_data.get("reason") or "")[:200]
    # Sukses sejati = rc 0 DAN tidak parkir DAN (ok bukan False) DAN (verified bukan False)
    # DAN state bukan unverified/failed. Default longgar hanya kalau aa tidak mengirim
    # field itu sama sekali (template lama / aa versi lama).
    verdict_bad = (aa_ok is False) or (aa_verified is False) or aa_state in ("unverified", "failed")
    # Cacat template (13 Des, #275): template tanpa langkah fill/click menjalankan
    # browser, keluar 0, form tetap kosong. Nol aksi nyata != sukses, dan ini
    # bukan blocker eksternal → parkir needs_operator, jangan bakar streak.
    _NOOP = ("goto", "screenshot", "sleep", "sleep_rand", "dismiss_overlays", "wait_for")
    try:
        _acts = db.execute(
            "SELECT COUNT(*) FROM exec_steps WHERE run_id=? AND ok=1 AND verb NOT IN (%s)"
            % ",".join("?" * len(_NOOP)), (run_key, *_NOOP)).fetchone()[0]
    except Exception:
        _acts = -1
    empty_actions = (rc == 0 and not parked and not verdict_bad and _acts == 0
                     and aa_state not in ("claimed", "verified", "done"))
    if empty_actions:
        shot0 = latest_proof(started, identity)
        db.execute("UPDATE opportunities SET status='needs_operator', outcome=?, updated_at=? WHERE id=?",
                   ("Template tanpa aksi (nol fill/click) — perlu template baru: " + (raw or "")[-120:],
                    now_iso(), card_id))
        set_setting("exec_fail_streak", "0")
        _finish_run(run_key or _find_run(card_id, tpl["id"], started), "needs_operator",
                    "unverified", "template tanpa aksi nyata (nol fill/click)", card=card_id, tpl=tpl["id"])
        event("park", card_name, "template tanpa aksi nyata (nol fill/click) — diparkir, streak direset")
        db.commit()
        print(f"⏸ hat-exec: '{card_name}' diparkir — template tanpa aksi nyata (bukti {shot0 or 'teks'})")
        return finish(0)
    shot = latest_proof(started, identity)
    uniq = proof_uniq(shot)
    # Bukti putih 1 warna = about:blank (bug #191): jangan pernah dicap done.
    qa_ok, qa_why = proof_qa(shot)
    if qa_ok is False:
        verdict_bad = True
        aa_state = "unverified"
        aa_reason = f"proof QA: {qa_why}"
    if qa_ok is not None:
        event("notice", card_name, f"proof QA {'OK' if qa_ok else 'TOLAK'}: {qa_why}")
    if uniq is not None and (uniq <= 3 or uniq < 0):
        verdict_bad = True
        aa_state = aa_state or "unverified"
        aa_reason = f"proof {'tidak terbaca' if uniq < 0 else f'blank (uniq={uniq})'}" + (
            f" · {aa_reason}" if aa_reason else "")

    if rc == 0 and not parked and not verdict_bad:
        proof = {"via": "exec", "run_id": run_key, "template": tpl["id"], "identity": identity, "exit": 0,
                 "parked": False, "proof_file": shot, "proof_uniq": uniq, "proof_qa": qa_why,
                 "verdict": aa_state or "verified", "reason": aa_reason, "at": now_iso()}
        # Opsi A (9 Des): situs yang compositor-nya pegged tidak bisa di-screenshot
        # (CITIZENS). Bukti = snapshot/teks progress aa; proof gambar kosong TIDAK
        # memblokir (proof_qa None, uniq None) — asal verdict-nya nyata.
        if not shot:
            proof["text_proof"] = (raw or "")[-500:]
            proof["proof_mode"] = "text"
            event("notice", card_name, "proof teks (tanpa screenshot): halaman tidak bisa di-capture")
        # Workspace baru dibuat di sini: run sukses = ada artefak yang layak disimpan.
        ws_dir, project_id = ensure_workspace(db, card_id, card_name)
        if ws_dir:
            event("notice", card_name, f"workspace: {ws_dir} (project {project_id})")
            proof["workspace"] = ws_dir
        ws_copy = copy_proof_to_workspace(db, card_id, shot)
        if ws_copy:
            proof["workspace_copy"] = ws_copy
        # Project satu-jalan langsung ditutup (aturan operator 2 Des): campaign yang
        # tidak punya task/quest harian tidak boleh menggantung di Garapan.
        why_close = ""
        if _is_repeatable(tpl, card_name):
            # Kartu berulang: status TETAP acc (gate cooldown yang mengatur irama),
            # project tetap aktif, outcome mencatat jadwal berikutnya.
            proof["repeat"] = {"daily": True, "cooldown_h": tpl.get("cooldown_h"),
                               "daily_at": tpl.get("daily_at") or None}
            db.execute("UPDATE opportunities SET outcome=?, reward='', proof_json=?, updated_at=?, "
                       "queue='daily' WHERE id=?",
                       (f"auto-exec harian · cooldown {tpl.get('cooldown_h')}j",
                        json.dumps(proof, separators=(",", ":")), now_iso(), card_id))
        else:
            closed, why_close = close_project_if_one_shot(db, project_id)
            if closed:
                proof["project_closed"] = True
            # Selesai-saja = keluar dari lane daily (kalau pernah salah masuk).
            db.execute("UPDATE opportunities SET status='done', outcome='auto-exec selesai', "
                       "reward='', proof_json=?, updated_at=?, queue='card' WHERE id=?",
                       (json.dumps(proof, separators=(",", ":")), now_iso(), card_id))
        # P4 (7 Des): tandai aa_sync kalau quest ini punya jembatan (kartu sudah
        # rampung lewat semi). Auto-sync (aa-sync-runs) cek status 'done_attached' →
        # run yang sama tidak akan memproses kartu ini dua kali (anti dobel-close
        # semi↔auto). INSERT OR IGNORE: kalau aa_sync menunjuk kartu LAIN (radar),
        # jangan diubah; UPDATE hanya row yang opp-nya match.
        try:
            db.execute("INSERT OR IGNORE INTO aa_sync (aa_quest_id, opp_id, source, status, updated_at) "
                       "VALUES (?,?,?,?,?)", (tpl["id"], card_id, "semi", "done_attached", now_iso()))
            db.execute("UPDATE aa_sync SET status='done_attached', updated_at=? "
                       "WHERE aa_quest_id=? AND opp_id=?", (now_iso(), tpl["id"], card_id))
        except sqlite3.Error:
            pass
        set_setting("exec_fail_streak", "0")
        feedback_clear(db, tpl["id"])
        if project_id:
            event("notice", card_name, f"project {project_id}: {why_close}")
        _finish_run(run_key or _find_run(card_id, tpl["id"], started), "done", aa_state or "verified", aa_reason, proof, card=card_id, tpl=tpl["id"])
        _lesson_after(card_id, tpl["id"], "done", started)
        event("done", card_name, f"template {tpl['id']} sukses · proof {shot or '-'}")
        db.commit()
        print(f"✅ hat-exec: '{card_name}' selesai lewat {tpl['id']} (proof {shot or '-'})"
              + (f" · harian, cooldown {tpl.get('cooldown_h')}j" if _is_repeatable(tpl, card_name) else ""))
        return finish(0)
    if rc == 0 and parked:
        # G2: parkir di step manual = butuh tangan operator, dan ticket itu tidak
        # akan selesai sendiri. Dulu kartu dibiarkan `acc`, jadi cron 15m mengulang
        # run browser yang sama sampai 96x/hari tanpa hasil. Kembalikan ke `new`
        # (satu kali) supaya percobaan berikutnya = keputusan operator.
        db.execute("UPDATE opportunities SET status='new', updated_at=? "
                   "WHERE id=? AND status='acc'", (now_iso(), card_id))
        event("park", card_name, f"template {tpl['id']} parkir di step manual — kartu kembali ke Peluang (new), butuh operator")
        _lesson_after(card_id, tpl["id"], "needs_operator", started)
        db.commit()
        print(f"⏸ hat-exec: '{card_name}' parkir di step manual — kartu balik ke new, tidak diulang otomatis")
        return finish(0)  # parkir itu hasil sah, bukan kegagalan
    if rc == 0 and verdict_bad:
        # aa selesai jalan tapi verdict-nya bukan sukses (unverified/failed) sementara
        # exit code 0. Kartu TETAP di antrean, streak naik, dan alasannya dicatat —
        # jangan pernah dicap done. Ini yang bikin kartu #19 palsu selesai.
        fails += 1
        set_setting("exec_fail_streak", str(fails))
        set_setting("exec_fail_at", now_iso())
        _finish_run(run_key or _find_run(card_id, tpl["id"], started), "failed", aa_state or "failed", aa_reason, card=card_id, tpl=tpl["id"])
        _lesson_after(card_id, tpl["id"], "failed", started)
        label = aa_state or ("ok=false" if aa_ok is False else "verified=false")
        feedback_write(db, tpl["id"], {"kind": "verify", "state": aa_state or label, "reason": aa_reason})
        event("fail", card_name,
              f"template {tpl['id']} {label} (exit 0) · streak {fails}/{STREAK_PARK} · {aa_reason}")
        if fails >= STREAK_PARK:
            event("park", card_name, f"{STREAK_PARK}x gagal — executor parkir, nunggu operator")
        db.commit()
        print(f"🚨 hat-exec: '{card_name}' TIDAK terverifikasi ({label}) — kartu tetap antrean. {aa_reason}")
        return finish(1)
    # aa bisa keluar dengan kode selain 10 saat Gate dilempar di dalam step
    # (mis. wallet connect: rc=2 + teks "approval #73 required"). Itu BUKAN gagal
    # biasa — perlakukan sebagai gate supaya kartu berhenti di needs_operator.
    if rc not in (0, 10, 99) and ("approval needed" in raw or "approval #" in raw or "aa gate approve" in raw):
        rc = 10
    if rc == 10:
        _finish_run(run_key or _find_run(card_id, tpl["id"], started), "needs_operator", "gate", "butuh approval operator", card=card_id, tpl=tpl["id"])
        _lesson_after(card_id, tpl["id"], "needs_operator", started)
        event("gate", card_name, f"butuh approval operator (exit 10) — {raw[-200:]}")
        # Bug 8 Des: verdict gate membiarkan kartu di acc → tick berikutnya mengulang
        # run yang sama (Mulle 3x dalam 10 menit). Parkir sampai operator approve.
        db.execute("UPDATE opportunities SET status='needs_operator', outcome=?, updated_at=?"
                   " WHERE id=? AND status='acc'",
                   ("butuh approval: " + (raw or "")[-140:], now_iso(), card_id))
        db.commit()
        print(f"🚨 hat-exec: kartu '{card_name}' butuh approval (exit 10). Lihat aa gate list.")
        return finish(0)
    if rc == 99:
        _finish_run(run_key or _find_run(card_id, tpl["id"], started), "killed", "killed", "KILL switch", card=card_id, tpl=tpl["id"])
        _lesson_after(card_id, tpl["id"], "failed", started)
        event("kill", card_name, "aa balik exit 99 — KILL switch aktif di sisi aa")
        print("🚨 hat-exec: aa exit 99 (KILL) — eksekusi berhenti. Cek ~/.airdrop-agent/KILL")
        return finish(1)

    # Tabrakan kunci browser (run manual `aa quest run` sedang jalan) bukan
    # kegagalan kartu: lewati tick, jangan naikkan streak, kartu tetap antrean.
    if rc != 0 and "browser dipakai proses lain" in (raw or "").lower():
        event("notice", card_name, "runner sibuk (proses aa lain) — tick dilewati, kartu tetap antrean")
        db.commit()
        print(f"⏭ hat-exec: kartu '{card_name}' dilewati — browser dipakai proses lain")
        return finish(0)

    # rc 2 (denied) / 3 (fail) / import gagal — streak naik, kartu tetap antre
    fails += 1
    set_setting("exec_fail_streak", str(fails))
    set_setting("exec_fail_at", now_iso())
    _finish_run(run_key or _find_run(card_id, tpl["id"], started), "failed", "failed", raw[-200:], card=card_id, tpl=tpl["id"])
    _lesson_after(card_id, tpl["id"], "failed", started)
    feedback_write(db, tpl["id"], {"kind": "run", "exit": rc, "reason": raw[-300:]})
    event("fail", card_name, f"exit {rc} · streak {fails}/{STREAK_PARK} · {raw[-300:]}")
    # Blocker yang TIDAK akan selesai sendiri (captcha / OTP email) → parkir jujur
    # ke needs_operator, jangan ulang 3x/hari. LoopLabs 8 Des: Turnstile menahan
    # submit, OTP tak pernah datang, tiap tick membakar 420 s.
    low = raw.lower()
    if ("captcha" in low or "otp tidak ditemukan" in low or "email otp" in low
            or "sign in" in low or "log in" in low or "login required" in low):
        db.execute("UPDATE opportunities SET status='needs_operator', outcome=?, updated_at=?"
                   " WHERE id=?", ("Blocker manual (captcha/OTP/login): " + raw[-160:], now_iso(), card_id))
        set_setting("exec_fail_streak", "0")
        event("park", card_name, "butuh operator (captcha/OTP/login) — kartu diparkir needs_operator")
        db.commit()
        print(f"⏸ hat-exec: '{card_name}' diparkir needs_operator (captcha/OTP/login)")
        return finish(0)
    if fails >= STREAK_PARK:
        event("park", card_name, f"{STREAK_PARK}x gagal — executor parkir, nunggu operator")
    db.commit()
    print(f"🚨 hat-exec: '{card_name}' GAGAL (exit {rc}, streak {fails}/{STREAK_PARK}) — {raw[-160:]}")
    return finish(1)


if __name__ == "__main__":
    from hat_common import mark
    try:
        rc = main()
        mark("exec", rc == 0, f"rc={rc}")
        sys.exit(rc)
    except Exception as e:  # noqa: BLE001 — cron boundary: crash harus jadi alarm, bukan traceback senyap
        import traceback; traceback.print_exc()
        print(f"🚨 hat-exec CRASH: {type(e).__name__}: {e}")
        mark("exec", False, f"crash {type(e).__name__}")
        sys.exit(1)
