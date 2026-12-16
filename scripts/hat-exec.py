#!/usr/bin/env python3
"""hat-exec — F5b executor cron (rebuild-final, 26 Nov; archive version + rebuild merged).

Reads status='acc' cards → matches the host against aa templates (by domain) →
aa quest import + run → parses the envelope + exit code → exec_events + writes the card back.
Silent except: ✅ success and 🚨 alarm (no-agent cron delivers stdout).

Env overrides (tests): HAT_DB, HAT_QUEST_DIR, HAT_AA_BIN, HAT_PROOF_DIR, HAT_KILL.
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
if not (_AGENT / "aa").is_dir():  # standalone: the agent is not inside the repo
    _AGENT = Path(os.environ.get("HAT_AA_CWD", "vendor/airdrop-agent"))
AA_HOME = os.environ.get("HAT_AA_HOME") or (
    str(_REPO / "data/aa-home") if (_REPO / "data/aa-home").is_dir()
    else str(HOME / ".airdrop-agent"))
_AA_VENV = _AGENT / ".venv/bin/aa"
AA_BIN = os.environ.get("HAT_AA_BIN", str(_AA_VENV) if _AA_VENV.exists() else "aa")
# The Camoufox engine needs its own venv (playwright 1.62); templates pick it via `engine:`.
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
MAX_PER_RUN = 1        # strict serial: one card per tick
LOCK_TTL = 1800        # 30 minutes — must be > RUN_TIMEOUT, else another runner steals the lock mid-run
RUN_TIMEOUT = 1200     # 20 minutes: template 600 + confirmation poll 450 + slack 150 (LOCK_TTL 1800 stays above)
ATTEMPT_HOLD = 45 * 60  # daily cards: hold 45 min after a FAILED attempt (prevents double tx)
PROBE_TIMEOUT = 90     # preflight only: never spend the full budget
STREAK_PARK = 3
STREAK_PARK_TTL = 2 * 3600  # global park expires after 2 hours — one broken template must not freeze every card forever
PARK_RECHECK = 6 * 3600   # a parked template is rechecked every 6 hours (recovers automatically if the page is healthy)
EVENT_KINDS = ("start", "step", "done", "fail", "gate", "park", "kill", "notice")


def _dotenv_get(path: Path, key: str) -> str:
    """KEY's value from a .env file, without touching os.environ."""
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
    """ISO strings from the DB can be naive (e.g. SQLite datetime('now')) — force UTC so
    a comparison with datetime.now(timezone.utc) does not raise TypeError."""
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def wib_day_window(now: datetime | None = None) -> tuple[str, str]:
    """Bounds of one WIB day (00:00–24:00 +07:00) as UTC ISO instants.

    NEVER compare string prefixes on a timestamp column: `updated_at` stores UTC,
    so `LIKE '2026-11-29%'` misses the 29 Nov 00:30 WIB card (28 Nov 17:30Z) and
    `LIKE '2026-11-28%'` puts it on the wrong day. SQLite `date(x,'utc')`
    cannot be relied on either (depends on the process TZ). Window + julianday honours the
    explicit offset in the value → the only correct path.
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
    """Full hostname (without www/app/dapp), WITHOUT stripping the env prefix.

    This function used to strip `testnet.`/`devnet.` too → `testnet.polyester.com`
    and `polyester.com` became the same string, so a MAINNET card matched a
    TESTNET template (and vice versa) — execution could go the wrong way. Env is now
    a separate dimension via `env_of()`.
    """
    h = (urlparse(url).hostname or "").lower()
    for p in SUBDOMAIN_NOISE:
        if h.startswith(p):
            h = h[len(p):]
    return h


def env_of(host: str) -> str:
    """'testnet' | 'devnet' | 'staging' | 'sepolia' | 'mainnet' from the hostname labels.

    The label is looked for anywhere, not only at the front: `foo.testnet.polyester.com`
    is testnet too. Checking only the prefix made such a host count as mainnet.
    """
    labels = (host or "").split(".")
    for name in ("testnet", "devnet", "staging", "sepolia"):
        if name in labels:
            return name
    return "mainnet"


def base_host(host: str) -> str:
    """Hostname without env labels — used to match the same domain."""
    labels = [x for x in (host or "").split(".") if x not in ("testnet", "devnet", "staging", "sepolia")]
    return ".".join(labels)


# One-shot cards never repeat even if the template wrongly sets `daily: true`.
# 13 Dec incident: a quantomgrid whitelist marked daily → repeated every 24 hours forever.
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
        # glob also loads .bak/.dot files (not only live templates) — an old backup
        # containing a verify URL caused doubled "REJECTED" log lines + shadowed live templates
        if p.name.startswith(".") or ".bak" in p.name:
            continue
        try:
            txt = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        # YAML quotes must be stripped: the builder writes url: "https://..." → the old
        # regex captured the quotes, startswith("http") was False, and the template was
        # treated as missing ("no matching template", card 217, 8 Dec). Same for id: "x".
        m = re.search(r"^id:\s*[\"\']?([^\"\'\s]+)", txt, re.M)
        qid = m.group(1) if m else p.stem
        m = re.search(r"^url:\s*[\"\']?([^\"\'\s]+)", txt, re.M)
        url = m.group(1) if m else ""
        # per-card engine (camoufox) — an old template without the key = chromium
        m = re.search(r"^engine:\s*[\"\']?(\w+)", txt, re.M)
        engine = m.group(1).lower() if m else "chromium"
        if qid in EXCLUDED_TEMPLATES or not url.startswith("http"):
            continue
        # Static gate (13 Dec): a verify that infers status from URL/path
        # produces a false positive (r390/r393: a page moved away from /c/ counted as
        # claimed without submitting). Such templates are not loaded.
        if "location.pathname" in txt or "location.href" in txt.split("verify:")[-1]:
            print(f"[hat-exec] template {qid} REJECTED: verify uses the URL as evidence", file=sys.stderr)
            continue
        # Repeating cards (11 Dec): `daily: true` + `cooldown_hours` → the card STAYS
        # acc after success and may only run again once the cooldown has passed.
        # Default 24 hours; a template without the key = one-shot (done after success).
        daily = bool(re.search(r"^daily:\s*(true|yes|1)\s*$", txt, re.M | re.I))
        m = re.search(r"^cooldown_hours:\s*[\"\']?(\d+)", txt, re.M)
        cooldown_h = int(m.group(1)) if m else (24 if daily else 0)
        # `daily_at: "08:00"` = a fixed WIB time, not an interval from the last run.
        m = re.search(r"^daily_at:\s*[\"\']?(\d{1,2}):(\d{2})", txt, re.M)
        daily_at = f"{int(m.group(1)):02d}:{m.group(2)}" if m else ""
        out.append({
            "id": qid, "file": str(p), "host": host_of(url), "url": url,
            "daily": daily, "cooldown_h": cooldown_h, "daily_at": daily_at,
            # YAML steps are indented ("  - wallet:") — the old regex `^- wallet:`
            # never matched, so wallet templates were treated as non-wallet.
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
    """Bump the stale count; the tpl is parked after 3x (P1-3: it used to notice every 15 minutes)."""
    n = stale_count(conn, tpl_id) + 1
    payload = dict(payload, count=n, at=now_iso())
    conn.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                 (f"template_stale:{tpl_id}", json.dumps(payload)))
    conn.commit()
    return n


def feedback_write(conn, tpl_id: str, payload: dict) -> None:
    """Store the template's runtime failure reason → read by the builder on rewrite.

    7 Dec lesson: a runtime failure (verify unknown / exit 3 chain / preflight)
    was only parked; the builder never knew why. Now the reason is kept
    in `tpl_feedback:<id>` and used as context for the next pass.
    """
    conn.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                 (f"tpl_feedback:{tpl_id}", json.dumps(dict(payload, at=now_iso()))))
    conn.commit()


def feedback_clear(conn, tpl_id: str) -> None:
    conn.execute("DELETE FROM settings WHERE key=?", (f"tpl_feedback:{tpl_id}",))
    conn.commit()


def repeat_gate(conn, tpl: dict, card_id: int) -> tuple[bool, str]:
    """Repeating-card gate: the last success is still inside the cooldown → do not run.

    Without this gate an `acc` card ran every 15-minute tick (ASCI: -2.5 tokens per
    tick). The cooldown is measured from this card+template's last `done` run, not from
    the wall clock — so a restart or a late cron does not shorten the interval.
    """
    hours = int(tpl.get("cooldown_h") or 0)
    if not tpl.get("daily") or hours <= 0:
        return (True, "")
    row = conn.execute(
        "SELECT MAX(ended_at) FROM exec_runs WHERE card_id=? AND template=? AND status='done'",
        (card_id, tpl["id"])).fetchone()
    last = row[0] if row else None
    # Fallback: _finish_run can fail to close the row (DB lock) even though the card
    # was already updated as successful. Without this the cooldown is lost and the card
    # runs again on the next tick (r375, 11 Dec). Use the card's updated_at when its outcome is daily.
    row2 = conn.execute("SELECT updated_at FROM opportunities WHERE id=? AND status='acc' "
                        "AND outcome LIKE 'auto-exec harian%'", (card_id,)).fetchone()
    cand = [x for x in (last, row2[0] if row2 else None) if x]
    if not cand:
        # Never succeeded but already tried: hold 45 min. A run that
        # FAILED while its tx already landed on chain used to repeat every 15-min
        # tick -> 4 pair-txs/day (ASCI, 14 Dec). Hold briefly, do not freeze for 12 hours.
        row3 = conn.execute(
            "SELECT MAX(started_at) FROM exec_runs WHERE card_id=? AND template=? AND status!='running'",
            (card_id, tpl["id"])).fetchone()
        t3 = parse_dt(row3[0]) if row3 and row3[0] else None
        if t3 and (datetime.now(timezone.utc) - t3).total_seconds() < ATTEMPT_HOLD:
            return (False, f"attempt-hold 45m (last attempt {t3.replace(tzinfo=None)})")
        return (True, "")
    stamps = sorted(x for x in (parse_dt(y) for y in cand) if x)
    if not stamps:
        return (True, "")
    t = stamps[-1]
    at = str(tpl.get("daily_at") or "")
    if at:
        # Fixed WIB time: may run once a day, after that time has passed.
        hh, mm = (int(x) for x in at.split(":"))
        now_wib = datetime.now(timezone.utc) + timedelta(hours=7)
        cutoff_wib = now_wib.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if now_wib < cutoff_wib:
            cutoff_wib -= timedelta(days=1)
        cutoff = cutoff_wib - timedelta(hours=7)
        if t >= cutoff:
            return (False, f"daily {at} WIB schedule already met (last {t.replace(tzinfo=None)})")
        return (True, "")
    left = hours * 3600 - (datetime.now(timezone.utc) - t).total_seconds()
    if left <= 0:
        return (True, "")
    return (False, f"cooldown {left / 3600:.1f}h of {hours}h (last {t.replace(tzinfo=None)})")


def notice_due(conn, key: str, hours: int = 6) -> bool:
    """True if the last notice for this key was > `hours` ago (stops spam every 15 minutes)."""
    row = conn.execute("SELECT value FROM settings WHERE key=?", (f"notice:{key}",)).fetchone()
    if row:
        last = parse_dt(row[0])
        if last and (datetime.now(timezone.utc) - last).total_seconds() < hours * 3600:
            return False
    conn.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (f"notice:{key}", now_iso()))
    conn.commit()
    return True


# Signs Chromium lost against client-side bot verification (invisible Turnstile,
# disabled submit). If they appear, the run is retried once via Camoufox (operator
# rule 10 Dec: "if chromium fails → switch straight to camoufox").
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

# aa state DB (gates) — read read-only by the resume-gate sweeper.
AA_STATE_DB = os.environ.get("HAT_AA_DB", str(HOME / ".airdrop-agent/data/state.sqlite3"))


def streak_expired(at_iso: str, ttl: int = STREAK_PARK_TTL,
                   now: datetime | None = None) -> bool:
    """Has the global (streak) park expired? Garbage/missing → True (never
    park forever because of a broken timestamp)."""
    try:
        at = datetime.fromisoformat(str(at_iso).replace("Z", "+00:00"))
    except ValueError:
        return True
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return ((now or datetime.now(timezone.utc)) - at).total_seconds() > ttl


def resume_gate_parked(conn, aa_db: str | None = None) -> list[str]:
    """needs_operator cards parked on GATE whose gate is no longer pending → acc.

    Approval can arrive via a bot DM (the bot resumes directly) or via the CLI
    (`aa gate approve <id> <code>`) — the CLI path does not touch the tracker DB, so
    without this sweeper the card parks forever (10 Dec: HERD stopped working
    after the operator approved; no process knew). Captcha/OTP parks
    (last event `park`) are NOT touched — those need a human hand.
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
    """Is the wallet wrapper alive? The real F5c path = the CLI wrapper (Foundry keystore), NOT the
    sign-server :8546 — that server is only used by the old browser-inject path. A TCP probe
    to :8546 parked EVERY wallet template permanently (28 Nov bug)."""
    if not os.path.exists(WM_BIN):
        return False, f"wrapper missing: {WM_BIN}"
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
    """Match a card to a template: same domain AND same env.

    Rule: `ch == th` or `ch.endswith("." + th)` (one-way subdomain), then env
    must be identical. Without the env check, a mainnet `polyester.com` card matched a
    `testnet.polyester.com` template (execution going the wrong way). The reverse direction
    (`th.endswith("." + ch)`) is dropped: a more specific template must not be
    used for a broader parent domain.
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
                continue  # mainnet vs testnet must never match each other
            return tpl
    return None


class ProgressTailer(threading.Thread):
    """Tail aa's `progress.jsonl` during a run and write it to `exec_steps`.

    Source of truth for the UI: file lines (aa writes synchronously). If the process dies,
    lines already written are still readable. Zero dependency on the aa schema.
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
                        # OR IGNORE, not OR REPLACE: REPLACE deletes+inserts and
                        # revives a row the finalizer JUST closed
                        # (13 Dec case 28 evidence: INSERT 7 ms AFTER the finalize event →
                        # an orphan 'running' run). A row that already exists = leave it.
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
                    # read once more for the final line (end)
                    if path and offset:
                        break
                time.sleep(0.5)
        except Exception as e:  # noqa: BLE001 — the tailer must not kill the run
            self.error = f"{type(e).__name__}: {e}"


def _http_ok(url: str) -> bool:
    """Is the page alive? Used when the browser probe fails (SPA/CF hangs)."""
    import urllib.request
    # URL from a card/channel: block internal targets before the request (SSRF, P1 16 Dec).
    try:
        from hat_common import url_public

        ok_url, _why = url_public(url)
    except Exception:  # noqa: BLE001 — guard missing = do not open the page
        return False
    if not ok_url:
        return False
    # Browser UA: the urllib default is blocked by Cloudflare (403) while curl/curl-UA gets 200.
    req = urllib.request.Request(url, headers={"User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0 Safari/537.36"), "Accept": "text/html,*/*"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return 200 <= r.status < 300 and len(r.read(4096)) > 200
    except Exception:  # noqa: BLE001 — any failure = unsure, leave it stale
        return False


def aa_call(args: list, engine: str = "chromium", timeout: int = RUN_TIMEOUT) -> tuple:
    """`aa <args>` → (rc, envelope_dict_or_None, raw_tail).

    engine: "camoufox" (template `engine: camoufox`) → run through venv-cf
    (camoufox + playwright 1.62) with AA_BROWSER_ENGINE=camoufox.
    """
    env = dict(os.environ)
    env["AIRDROP_HOME"] = AA_HOME
    # AA_WALLET_MODE: the process env wins; if empty, follow AA_HOME/.env, then
    # default to `internal`. `setdefault(..., "wm")` used to force a wrapper path
    # the kit does NOT bundle, so every wallet operation failed closed (16 Dec audit, P0 #6).
    if not (env.get("AA_WALLET_MODE") or "").strip():
        env["AA_WALLET_MODE"] = _dotenv_get(Path(AA_HOME) / ".env", "AA_WALLET_MODE") or "internal"
    env.setdefault("DISPLAY", ":99")  # aa headful (Xvfb :99) — without this the browser fails to launch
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
    """(ok, err, rc) — True if installed (ok, or 'quest exists' = already-imported).

    rc is returned so the caller can translate the aa exit contract: `10` = needs an
    approval gate, `99` = KILL. rc used to be discarded and an import needing a gate fell
    to rc=3 (ordinary fail) → misleading alarm, streak rising for no reason.
    """
    rc, env_j, raw = aa_call(["quest", "import", tpl["file"]])
    if env_j and env_j.get("ok"):
        return True, "", rc
    err = str((env_j or {}).get("error") or raw)
    if "quest exists" in err:
        # The template was edited but the aa cache is still the old version: `import` refuses
        # because the id already exists, and the run uses the old YAML (incident: the wallet
        # step was never used). `quest remove` DELETES the runtime file, so copy the YAML to a
        # temp file first — otherwise the next import points at a missing file.
        import tempfile
        src = Path(tpl["file"])
        tmpdir = Path(tempfile.mkdtemp(prefix="hat-tpl-"))
        copy = tmpdir / f"{tpl['id']}.yaml"
        if src.exists():
            copy.write_text(src.read_text())
        aa_call(["quest", "remove", tpl["id"]])
        rc2, env2, raw2 = aa_call(["quest", "import", str(copy)])
        # `quest remove` deletes the YAML in QUEST_DIR. Without writing it back, the template
        # disappears from the folder and match_template never finds it.
        if src.exists() or copy.exists():
            target = QUEST_DIR / f"{tpl['id']}.yaml"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text((src if src.exists() else copy).read_text())
        if env2 and env2.get("ok"):
            return True, "refreshed", rc2
        err2 = str((env2 or {}).get("error") or raw2)
        if "quest exists" in err2:
            # `remove` unavailable/denied (e.g. a stub/another aa version) — never
            # turn "already installed" into a failure, that was the old behaviour.
            return True, "already-imported", rc2
        return False, f"refresh failed rc={rc2} {err2[:160]}", rc2
    if "quest exists" in err:
        return True, "already-imported", rc
    return False, f"rc={rc} {err[:200]}", rc


def latest_proof(since_ts: float, identity: str | None = None):
    """Newest PNG since the run started. With `identity`: MUST be prefixed with that identity.

    No global fallback (16 Dec P1 audit): a PNG owned by another identity was used
    as proof for this card — fake evidence indistinguishable in the report.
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
    """Number of unique colours in the screenshot. 1–3 = blank page/about:blank; -1 = not
    a valid image. Neither is evidence — the gate below rejects them."""
    if not path:
        return None
    try:
        from PIL import Image  # noqa: PLC0415 — only used when checking evidence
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
    """The folder is reused ONLY if meta.json tracker_project_id matches; otherwise a suffix."""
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
    """Project workspace path (even if not created yet). Used by custom steps via HAT_WORKSPACE."""
    try:
        row = db.execute("SELECT workspace FROM projects WHERE opp_id=? AND workspace IS NOT NULL LIMIT 1",
                         (card_id,)).fetchone()
        if row and row[0]:
            return row[0]
    except Exception:  # noqa: BLE001
        pass
    return os.path.join(AIRDROP_ROOT, _resolve_slug(_slugify(card_name), card_id))


def ensure_workspace(db, opp_id: int, card_name: str):
    """Project row + workspace folder for an acc card. Returns (path, project_id) or (None, None)."""
    # is there already a project for this card?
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
            # simple placeholder substitution in template text files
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
        # Fill url+category from the opportunity card — hardcoded ''/'other' made
        # auto-processed cards born without a link & category (empty in the UI).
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
        # folder failure ≠ execution failure — continue without a workspace (the "manual folder" pattern)
        print(f"⚠️ hat-exec: workspace failed ({type(e).__name__}: {str(e)[:60]}) — execution continues without a folder")
        return None, None


def copy_proof_to_workspace(db, opp_id: int, proof_name: str | None):
    """Copy the proof PNG to <workspace>/artifacts/ — evidence travels with the project."""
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
    """Exec succeeded: a project with NO recurring need is closed immediately.

    Operator rule (2 Dec): "it depends on which project is being worked — if there is no
    daily task/quest or tx needed every day, then it is straight done."
    Recurring = a task with freq daily/weekly OR a task with kind='cron'. Zero recurring tasks =
    a one-shot campaign → project finished, do not leave it hanging in Garapan.
    Projects that are not 'active' (archived/done) are not touched.
    """
    if not project_id:
        return (False, "zero project (workspace failed to create)")
    row = db.execute("SELECT status FROM projects WHERE id=?", (project_id,)).fetchone()
    if not row:
        return (False, "project missing")
    if str(row[0]) != "active":
        return (False, f"project status '{row[0]}' — not touched")
    n = db.execute(
        "SELECT COUNT(*) FROM tasks WHERE project_id=? "
        "AND (freq IN ('daily','weekly') OR COALESCE(kind,'manual')='cron')",
        (project_id,),
    ).fetchone()[0]
    if n:
        return (False, f"{n} task berulang — project tetap aktif")
    db.execute("UPDATE projects SET status='done', updated_at=? WHERE id=?", (now_iso(), project_id))
    return (True, "zero recurring tasks")


def _find_run(card_id: int, template: str, since_ts: float) -> str | None:
    """Find a run_key when the tailer had not yet located the progress directory.

    Real race (run 249): the run finished before the tailer INSERTed into exec_runs,
    `_finish_run(None)` became a no-op, then the run row was born later and left
    `running`. This fallback closes the matching row (card+template, started >= since).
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


# Orphan `running` row closure is now query-based in `_finish_run` (no global state).


def sweep_runs(older_min: int = 30) -> int:
    """Close `running` runs whose process is gone (e.g. a gateway restart).

    Rows still being worked by a live process are not touched: age < older_min.
    """
    try:
        conn = sqlite3.connect(DB_PATH, timeout=10)
        conn.execute("PRAGMA busy_timeout=5000")
        n = conn.execute(
            "UPDATE exec_runs SET status='failed', verdict='failed',"
            " reason='sweep: run without a process', ended_at=?"
            # datetime() on both sides: started_at is written as ISO 'T' (+00:00),
            # datetime('now') is space-separated — raw string comparison meant a
            # run stuck TODAY was never swept (only the date differed).
            " WHERE status='running' AND datetime(started_at) < datetime('now', ?)",
            (now_iso(), f"-{int(older_min)} minutes")).rowcount
        conn.commit(); conn.close()
        if n:
            print(f"[hat-exec] sweep: {n} stuck runs closed")
        # AA zombies: the executor kills the process mid-step, so AA never
        # closes its row — the card looks "running" forever (r413/r414).
        try:
            aa = sqlite3.connect(str(Path(AA_HOME) / "data/state.sqlite3"), timeout=10)
            z = aa.execute(
                "UPDATE runs SET status='failed', ended_at=?,"
                " error='sweep: process dead (executor timeout)'"
                " WHERE status='running' AND datetime(started_at) < datetime('now', ?)",
                (now_iso(), f"-{int(older_min)} minutes")).rowcount
            aa.commit(); aa.close()
            if z:
                print(f"[hat-exec] sweep: {z} stuck aa runs closed")
        except sqlite3.Error:
            pass
        return n
    except sqlite3.Error:
        return 0


FEEDBACK_DAYS = 14


def proof_qa(shot_path: str | None) -> tuple[bool | None, str]:
    """Vision QA: the evidence screenshot MUST show an explicit success confirmation.

    8 Dec evidence (LoopLabs): the card was marked done while the screenshot was still a
    "Sign up for LOOP" modal with an empty email — the template's verify treated the modal as
    finished. This gate rejects such evidence; vision unavailable = does not
    block (None), so the cron does not depend on one provider.

    PRIVACY (16 Dec P1 audit): screenshots can contain email/handle/balance. Sending them
    to an external LLM provider is now OPT-IN: `HAT_VISION_EXTERNAL=1`. Off by default.
    """
    if os.environ.get("HAT_NO_VISION") == "1":   # test suite: do not call the network
        return None, "vision disabled (env)"
    if os.environ.get("HAT_VISION_EXTERNAL") != "1":
        return None, "external vision off — set HAT_VISION_EXTERNAL=1 for image QA"
    if not shot_path or not Path(shot_path).is_file():
        return None, "no screenshot"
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
        return None, f"image failed to load: {type(e).__name__}"
    try:
        conn = sqlite3.connect(DB_PATH, timeout=10)
        cfg = dict(conn.execute(
            "SELECT key, value FROM settings WHERE key IN "
            "('vision_enabled','vision_provider','vision_model')").fetchall())
        conn.close()
    except sqlite3.Error:
        cfg = {}
    if cfg.get("vision_enabled", "1") == "0":
        return None, "vision inactive"
    prov = cfg.get("vision_provider") or "provider-a"
    model = cfg.get("vision_model") or "nemotron-3.5-super-vl"
    msgs = [{"role": "user", "content": [
        {"type": "text", "text": (
            "You QA airdrop quest evidence. Look at this screenshot. Is there an explicit "
            "SUCCESS confirmation (e.g. 'you're on the list', 'check your email', "
            "ticket/visa/claim succeeded)? An empty form, a signup modal still open, "
            "or a button not yet pressed = NOT success. Reply with ONLY JSON: "
            '{"success": true|false, "why": "<=120 char"}')},
        {"type": "image_url", "image_url": {"url": data_url}}]}]
    errs: list = []
    try:
        txt, _used = pc.call_llm_chain(prov, model, msgs, max_tokens=120, timeout=90, errors=errs)
    except Exception as e:  # noqa: BLE001
        return None, f"vision error {type(e).__name__}"
    if not txt:
        return None, f"vision empty {errs[:2]}"
    m = re.search(r"\{.*\}", txt, re.S)
    try:
        d = json.loads(m.group(0)) if m else {}
    except ValueError:
        return None, "answer is not JSON"
    if isinstance(d.get("success"), bool):
        return d["success"], str(d.get("why") or "")[:160]
    return None, "success field missing"


def feedback_prune(db, days: int = FEEDBACK_DAYS) -> int:
    """Retention for `tpl_feedback:<tpl>`: drop anything older than `days` (max once/24 h).

    Feedback is only context for the next rewrite; after two weeks it misleads
    more (the template has changed) than it helps.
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
        if when is None or when < cutoff:   # unreadable = garbage, drop it
            db.execute("DELETE FROM settings WHERE key=?", (key,))
            n += 1
    db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('tpl_feedback_pruned_at',?)",
               (str(int(time.time())),))
    db.commit()
    if n:
        print(f"[hat-exec] prune: {n} tpl_feedback older than {days} days deleted")
    return n


EXEC_STEPS_DAYS = 14


def prune_steps(db, days: int = EXEC_STEPS_DAYS) -> int:
    """exec_steps retention: 14 days, at most once per 24 hours (called from the tick)."""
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
        print(f"[hat-exec] prune: {n} exec_steps older than {days} days deleted")
    return n


def _finish_run(run_key: str | None, status: str, verdict: str, reason: str, evidence=None,
                card: int | None = None, tpl: str | None = None, retries: int = 3) -> None:
    """Close THIS run row, then other `running` rows for the same card+template.

    Real race (run 277, 4 Dec): the tailer found the progress dir and INSERTed a
    'running' row AFTER the finalizer ran UPDATE by id → 0 rows, an orphan row
    left 'running' (the card was already done). There used to be a "rest" closure block
    reading `_RUN_CTX` — that variable was NEVER set, so dead code.
    Now: a short retry (tailer flush) + query-based closure, with no global state.
    """
    args_common = (status, verdict, (reason or "")[:300], now_iso(),
                   json.dumps(evidence, separators=(",", ":")) if evidence else None)
    try:
        conn = sqlite3.connect(DB_PATH, timeout=10)
        conn.execute("PRAGMA busy_timeout=5000")
        for _ in range(4):  # ~1.5 s total: enough for the tailer flush, does not hold the run
            if not run_key:
                break
            # status='running' guard: a run already closed manually (invalid/false_positive)
            # must NOT be overwritten by a delayed finalize — that revived the fake
            # r390/r393 (13 Dec) after correction.
            n = conn.execute("UPDATE exec_runs SET status=?, verdict=?, reason=?, ended_at=?, evidence_json=?"
                             " WHERE id=? AND status='running'", (*args_common, run_key)).rowcount
            if n:
                break
            time.sleep(0.5)
        # Orphans: other 'running' rows for this run's card+template. If the run_key row
        # is not born YET (late tailer), the caller's card/tpl still closes it.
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
        # A momentary lock must not swallow the 'running' row (proven 8 Dec: r314 orphan,
        # the 'fail' event written but exec_runs stayed running). Retry once.
        if retries > 0:
            time.sleep(1.0)
            _finish_run(run_key, status, verdict, reason, evidence, card, tpl, retries - 1)
        else:
            _queue_finalize(run_key, status, verdict, reason, card, tpl)
            print(f"⚠️ _finish_run FAILED to close {run_key or card} ({status}) — queued, "
                  f"applied on the next tick", file=sys.stderr)


def _queue_finalize(run_key, status, verdict, reason, card, tpl) -> None:
    """Persist a failed finalize so the next tick closes it. Without this an
    exec_runs row is left 'running' (r318 CITIZENS, r321 Mulle, 9 Dec)."""
    try:
        with open(FINALIZE_QUEUE, "a", encoding="utf-8") as f:
            f.write(json.dumps({"run_key": run_key, "status": status, "verdict": verdict,
                                "reason": (reason or "")[:300], "card": card, "tpl": tpl,
                                "at": now_iso()}, separators=(",", ":")) + "\n")
    except OSError:
        pass


def apply_finalize_queue() -> int:
    """Apply the finalize queue at the start of the tick. Claim first (delete the file) so a
    new failure is not deleted along with it — a failing _finish_run re-queues itself."""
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
    """Latest (aa) runs.id for this template since the run started — lesson material."""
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
    """Detached lesson writer: its exit status is ignored, zero effect on the run verdict."""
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
        log.close()  # the child inherits its own fd
    except Exception:  # noqa: BLE001 — isolation: a lesson must not fail the run
        pass


def repeat_selftest() -> int:
    """Daily gate test: cooldown interval + fixed WIB time. `hat-exec.py --self-test`."""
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
        ("empty → runs", {}, [], True),
        ("fixed time, cutoff passed → runs", {"daily": True, "cooldown_h": 24, "daily_at": daily_at}, [before_cut], True),
        ("fixed time, already ran after cutoff → hold", {"daily": True, "cooldown_h": 24, "daily_at": daily_at}, [after_cut], False),
        ("cooldown 12h, 1h ago → hold", {"daily": True, "cooldown_h": 12, "daily_at": ""}, [ts(hours=1)], False),
        ("cooldown 12h, 13h ago → runs", {"daily": True, "cooldown_h": 12, "daily_at": ""}, [ts(hours=13)], True),
        ("one-shot (daily False) → runs", {"daily": False, "cooldown_h": 0, "daily_at": ""}, [ts(minutes=1)], True),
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
    held = {"lock": False}  # True only if this run successfully claimed exec_lock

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
        # Sweep orphan 'running' rows BEFORE exiting. 13 Dec evidence: the tailer wrote
        # the exec_runs row 7 ms AFTER the finalizer finished (run_key no longer matched)
        # -> an eternal 'running' row, the card looks "running" forever.
        # Sweep with a delay: give the tailer a chance to finish, then close.
        try:
            # early gates (kill/streak/quota) exit BEFORE `started` is set
            try:
                base = started
            except NameError:
                base = time.time() - 300
            since = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(base - 120))
            # status follows the exit code: a SUCCESSFUL run (cards 20/207, 13 Dec) was
            # tagged 'failed' only because its row was born after the finalizer —
            # the card was done + proof attached, yet the run was recorded failed. rc=0 -> completed.
            sweep_status = "completed" if code == 0 else "failed"
            for _ in range(4):
                n = db.execute(
                    f"UPDATE exec_runs SET status='{sweep_status}', verdict='orphan-tailer',"
                    " reason='closed by the executor on exit (orphan tailer row)', ended_at=?"
                    " WHERE status='running' AND card_id=? AND started_at>=?",
                    (now_iso(), card_id, since)).rowcount
                db.commit()
                if n == 0:
                    break
                time.sleep(0.35)
        except Exception:
            # an early gate can exit before `card_id` exists — never
            # fail the exit code just because of this sweep (suite 1-8 regression)
            pass
        # The lock is released only if THIS RUN holds it. `finish()` used to always
        # write exec_lock=0 — if we lost the lock-claim race, we would release
        # the lock belonging to another runner that is still working.
        if held["lock"]:
            set_setting("exec_lock", "0")
        db.commit()
        db.close()
        return code

    # Recovery ALWAYS runs — before any gate. The sweep + finalize-queue replay used to
    # sit AFTER gates 1/3, so when the executor was parked (streak) or
    # KILLed, orphan run rows were never closed and the finalize queue was never
    # drained: r337 HERD left 'running' for 85 minutes (10 Dec).
    try:
        sweep_runs()
        if (applied := apply_finalize_queue()):
            print(f"[hat-exec] finalize queue applied: {applied}")
    except sqlite3.Error as e:
        print(f"⚠️ hat-exec: run recovery failed ({type(e).__name__}: {str(e)[:60]})")

    # Gate 1 — KILL switch (the hardest)
    if KILL_FILE.exists():
        event("kill", None, f"KILL file present ({KILL_FILE}) — execution stopped")
        print(f"🚨 hat-exec: KILL SWITCH active ({KILL_FILE}) — all execution stopped. "
              "Delete that file to continue.")
        return finish(1)

    # Gate 2 — executor disabled
    if setting("exec_enabled") != "1":
        return finish(0)
    # Gate 3 — park (fail streak)
    try:
        fails = int(setting("exec_fail_streak", "0") or 0)
    except ValueError:
        fails = 0
    if fails >= STREAK_PARK:
        # A global park is an emergency brake, not a life sentence. Without a TTL, one
        # broken template froze EVERY card forever and silently — exactly the
        # "everything stopped working" complaint (10 Dec: HERD 3x unverified).
        if streak_expired(setting("exec_fail_at", "")):
            set_setting("exec_fail_streak", "0")
            event("notice", None, f"streak park expired (>{STREAK_PARK_TTL // 3600}h) — executor resumes")
            print(f"[hat-exec] streak park expired — executor running again")
        else:
            if notice_due(db, "streak_park", hours=1):
                print(f"🚨 hat-exec: executor PARKED — {fails}x consecutive failures. "
                      f"Auto-reset within {STREAK_PARK_TTL // 3600} hours "
                      f"(or manually: settings exec_fail_streak=0)")
            return finish(0)
    # Gate 4 — serial lock (ATOMIC claim, before any expensive work)
    try:
        lock = float(setting("exec_lock", "0") or 0)
    except ValueError:
        lock = 0.0
    if lock and (time.time() - lock) < LOCK_TTL:
        return finish(0)
    # Claim the lock with a conditional UPDATE: of two processes passing gate 4 at once
    # only one wins (rowcount=1). The lock used to be written AFTER the probe (which can
    # take 7 minutes) → a cron tick and the run-now button could run at the same time.
    # The `exec_lock` row may not exist in a fresh DB: the conditional UPDATE hits 0 rows and
    # reads as "lost the race" → the executor stays silent forever. Ensure the row exists first.
    db.execute("INSERT OR IGNORE INTO settings(key, value) VALUES('exec_lock', '0')")
    now_ts = str(int(time.time()))
    cur = db.execute(
        "UPDATE settings SET value=? WHERE key='exec_lock' AND (value IS NULL OR value=? OR CAST(? AS REAL)-CAST(value AS REAL) >= ?)",
        (now_ts, "0", now_ts, LOCK_TTL))
    db.commit()
    if cur.rowcount == 0:
        return finish(0)  # lost the race — another runner already holds the lock
    held["lock"] = True
    st["exec_lock"] = now_ts
    prune_steps(db)
    feedback_prune(db)
    # Approval sweeper: GATE-parked cards whose gate is now clear (approved via the
    # CLI, or approved before the 10 Dec DM fix) return to acc. Without this no
    # process knows the operator approved — the card stalls forever.
    try:
        for _name in resume_gate_parked(db):
            event("notice", _name, "auto-resume: gate clear → acc")
    except sqlite3.Error as e:
        print(f"⚠️ hat-exec: resume gate failed ({type(e).__name__}: {str(e)[:60]})")
    # Gate 5 — daily quota (only cards via exec today)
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
    # Two lanes (13 Dec): 'daily' = recurring routine, NO quota; 'card' = new cards,
    # bounded by exec_daily_max. Daily comes first, and daily cards hitting a cooldown
    # are skipped by repeat_gate below — so the card lane still gets its tick.
    queue = db.execute(
        "SELECT id, name, links_json, COALESCE(queue,'card') AS lane "
        "FROM opportunities WHERE status='acc' "
        "AND (COALESCE(queue,'card')='daily' OR ?) "
        "ORDER BY COALESCE(queue,'card')='daily' DESC, updated_at LIMIT 200",
        (1 if card_open else 0,)).fetchall()
    if not queue:
        if not card_open:
            print(f"[hat-exec] new-card quota exhausted ({done}/{daily_max}) — daily lane empty")
        return finish(0)
    # Gate 7 — zero templates read
    templates = load_templates()
    if not templates:
        print(f"🚨 hat-exec: zero templates read in {QUEST_DIR}")
        return finish(1)

    identity = setting("exec_identity", "executor1") or "executor1"
    # WM-1: the sign/tx bridge = the wallet-management wrapper (Foundry keystore + governor).
    # P1-4: do not assume it is alive — probe the wrapper (address executor1). Failure = wallet
    # cards are parked with an honest notice, instead of running and getting stuck at the gate.
    # Wallet labels are case-sensitive & a different namespace from exec_identity (aa 'executor1'
    # vs wrapper 'Executor1') — read it from settings, do not hardcode.
    WM_ENABLED, wm_info = wm_ready(setting("wm_label", "Executor1") or "Executor1")
    print(f"[hat-exec] wallet wrapper: {'OK ' + wm_info if WM_ENABLED else 'FAILED — ' + wm_info}")

    # Take the first card with a runnable (non-wallet) template;
    # other cards get an honest notice event and stay in the queue.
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
                event("notice", card_name, f"template {tpl['id']} parked ({parked}x stale) — rewrite first, card stays queued")
            # A park MUST NOT lock permanently. `continue` here used to mean a parked
            # template was never preflighted again, so the reset path
            # below (preflight OK → counter reset) was unreachable: the only
            # way to recover was an operator deleting the DB row by hand. Now a
            # parked template is still preflighted ONCE per PARK_RECHECK (a healthy page =
            # automatic recovery); if it still fails, stale_bump raises the count.
            try:
                last = parse_dt((json.loads(setting(f"template_stale:{tpl['id']}", "{}")) or {}).get("at", ""))
            except (ValueError, TypeError):
                last = None
            if last and (datetime.now(timezone.utc) - last).total_seconds() < PARK_RECHECK:
                continue
            event("notice", card_name, f"template {tpl['id']} parked — rechecking the page")
            picked = (card_id, card_name, tpl)
            break
        ok_rep, rep_why = repeat_gate(db, tpl, card_id)
        if not ok_rep:
            if notice_due(db, f"cooldown:{card_id}:{tpl['id']}"):
                event("notice", card_name, f"daily card not due yet — {rep_why}")
            continue
        if tpl["wallet"] and not WM_ENABLED:
            if notice_due(db, f"wallet:{tpl['id']}"):
                event("notice", card_name, f"template {tpl['id']} butuh wallet — wallet wrapper gagal ({wm_info[:80]})")
            continue
        picked = (card_id, card_name, tpl)
        break

    if not picked:
        db.commit()
        return finish(0)  # every card is blocked by an honest gate (the notice is already written)

    card_id, card_name, tpl = picked
    # F8 pre-flight: revalidate the target page BEFORE execution (a template is never blindly trusted)
    # Probe = a guard, not the work: short budget (8 Dec, CITIZENS hung
    # 420 s even though curl got 200 in 1.2 s — 7 minutes wasted every tick).
    pre = aa_call(["quest", "probe", tpl["url"], "--identity", identity], timeout=PROBE_TIMEOUT)
    pre_data = (pre[1] or {}).get("data") or {} if isinstance(pre[1], dict) else {}
    pre_text = (pre_data.get("text") or "").lower()
    pre_ok = bool(pre_data) and pre_data.get("cf") in ("clear", "", None)
    if not pre_ok and _http_ok(tpl["url"]):
        # Fallback: the browser probe can hang on SPA/CF; HTTP 200 = the page is alive.
        pre_ok = True
        event("notice", card_name, f"probe failed (timeout/CF), HTTP fallback OK — {tpl['url'][:60]}")
        db.commit()
    if not pre_ok:
        # page dead/CF-blocked → skip + mark stale + group notification (card stays queued)
        n = stale_bump(db, tpl["id"], {"url": tpl["url"], "cf": pre_data.get("cf"), "reason": "preflight failed"})
        feedback_write(db, tpl["id"], {"kind": "preflight", "cf": pre_data.get("cf"), "url": tpl["url"]})
        if n <= 2:
            event("notice", card_name, f"template {tpl['id']} STALE {n}/3 — preflight failed (cf={pre_data.get('cf')}) — card stays queued")
        elif n == 3:
            event("notice", card_name, f"template {tpl['id']} PARKED after 3x stale — rewrite the template, card stays queued")
        print(f"🚨 hat-exec: template {tpl['id']} stale/dead — page not ready (cf={pre_data.get('cf')}). Needs a rewrite.")
        return finish(0)
    # Preflight PASSED = the failure run ends. Reset the stale counter.
    # Without this `template_stale` only ever went up: 3 momentary failures
    # spread over days (CF challenge, page deploying) parked the template
    # FOREVER even after the page got healthy — and no code path ever
    # deleted that key. The counter must measure CONSECUTIVE failures.
    if stale_count(db, tpl["id"]):
        db.execute("DELETE FROM settings WHERE key=?", (f"template_stale:{tpl['id']}",))
        event("notice", card_name, f"template {tpl['id']} recovered — stale counter reset")
    event("notice", card_name, f"preflight OK — {tpl['url'][:60]}")
    # Re-read the page: a template is never blindly trusted. If a button label or a field
    # id is gone from the live page, say so NOW (AA still has an
    # LLM recovery path) so a failure does not appear without a cause.
    try:
        _tt = Path(tpl["file"]).read_text(encoding="utf-8", errors="replace")
        _lbl = (re.search(r"^[ \t]*-[ \t]*click(?:_topmost|_optional)?:[ \t]*[\"']?([^\"'\n]+)", _tt, re.M) or [None, ""])[1].strip()
        _fld = (re.search(r"selector:[ \t]*[\"']?([#.\w-]+)", _tt) or [None, ""])[1].strip()
        _ids = {str(f.get("id")) for f in (pre_data.get("fields") or [])}
        if _lbl and _lbl.lower() not in pre_text:
            event("notice", card_name, f"template label '{_lbl[:40]}' not on the page — AA re-resolves it via the DOM")
        if _fld.startswith("#") and _fld[1:] not in _ids:
            event("notice", card_name, f"template field {_fld} not on the page — fill will remap")
        db.commit()
    except Exception as e:  # noqa: BLE001 — diagnostics only, do not fail the run
        event("notice", card_name, f"preflight re-read failed: {type(e).__name__}")
    db.commit()
    # Workspace is NOT created here. `ensure_workspace()` used to be called before the run,
    # so a project row + ./workspace/<slug> folder was born even if the quest
    # ended up blocked/parked — empty folders piled up. Now it is created only when
    # there is a real result (rc=0, not parked), right before the proof is copied.
    db.commit()
    event("start", card_name, f"template {tpl['id']} · identity {identity}")
    db.commit()

    started = time.time()
    ok_imp, err_imp, rc_imp = aa_import(tpl)
    tailer = ProgressTailer(tpl["id"], card_id, card_name, tpl["id"], identity)
    tailer.start()
    fell_back = False  # set to True if the chromium run was retried via camoufox
    try:
        if ok_imp:
            _args = ["quest", "run", tpl["id"], "--identity", identity]
            _eng = str(tpl.get("engine") or "chromium")
            if _eng == "camoufox":
                _args.append("--headful")
            # Custom steps read HAT_WORKSPACE → project code lives in the workspace, not a separate folder
            os.environ["HAT_WORKSPACE"] = _ws_hint(db, card_id, card_name)
            rc, env_j, raw = aa_call(_args, engine=_eng)
            os.environ.pop("HAT_WORKSPACE", None)
            # Automatic fallback: headless Chromium blocked by bot verification →
            # retry ONCE via Camoufox; the Camoufox result is used, so a
            # Chromium failure neither bumps the streak nor parks.
            if (_eng != "camoufox" and os.path.exists(AA_CF_BIN) and rc not in (10, 99)
                    and (rc != 0 or _not_verified(env_j)) and bot_verify_blocked(raw)):
                event("notice", card_name, "chromium blocked by bot verification → retry once via camoufox")
                db.commit()
                rc_c, env_c, raw_c = aa_call(_args + ["--headful"], engine="camoufox")
                still_blocked = (rc_c not in (10, 99) and bot_verify_blocked(raw_c)
                                 and (rc_c != 0 or _not_verified(env_c)))
                event("notice", card_name,
                      "camoufox hit bot verification too" if still_blocked
                      else f"camoufox: proceeding (rc {rc_c}) — result used")
                rc, env_j, raw = rc_c, env_c, raw_c
                fell_back = True
        elif rc_imp == 10:
            # the import also needs operator approval — do not tag "fail", pass exit 10 through
            rc, env_j, raw = 10, None, f"import needs approval: {err_imp}"
        elif rc_imp == 99:
            rc, env_j, raw = 99, None, f"import KILL: {err_imp}"
        else:
            rc, env_j, raw = 3, None, f"import failed: {err_imp}"
    finally:
        tailer.stop_flag.set()
        tailer.join(timeout=6)
    run_key = tailer.run_id
    if fell_back:
        # Two runs happened (chromium failed + camoufox); link the evidence to the Camoufox run.
        run_key = _find_run(card_id, tpl["id"], started) or run_key
    # aa's exit contract LEAKS: `aa quest run` always exits 0 even when it failed
    # (cli.py:561 → envelope_run → emit(True, data) → EXIT_OK). The exit code alone is not
    # enough — the verdict inside the envelope MUST be read. Three signals are checked:
    #   data.parked   → manual step, card stays queued (a legitimate park, not success)
    #   data.ok       → False = the run failed even with exit 0
    #   data.verified → True only if aa really verified the result
    # Only `parked` used to be read, so the `unverified`/`failed` state (ok:false,
    # parked:false, exit 0) was tagged `done` — a falsely finished card, workspace created,
    # empty proof recorded. Proven on card #19 Polyester (the "Verify to claim" gate
    # was unfinished but the status became done).
    _data = ((env_j or {}).get("data") or {}) if isinstance(env_j, dict) else {}
    parked = bool(_data.get("parked"))
    aa_ok = _data.get("ok")
    aa_verified = _data.get("verified")
    aa_state = str(_data.get("state") or "")
    aa_reason = str(_data.get("reason") or "")[:200]
    # True success = rc 0 AND not parked AND (ok is not False) AND (verified is not False)
    # AND state not unverified/failed. The loose default applies only when aa sends no
    # such field at all (old template / old aa version).
    verdict_bad = (aa_ok is False) or (aa_verified is False) or aa_state in ("unverified", "failed")
    # Template defect (13 Dec, #275): a template with no fill/click step runs the
    # browser, exits 0, and the form stays empty. Zero real actions != success, and this
    # is not an external blocker → park needs_operator, do not burn the streak.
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
                   ("Template with no action (zero fill/click) — needs a new template: " + (raw or "")[-120:],
                    now_iso(), card_id))
        set_setting("exec_fail_streak", "0")
        _finish_run(run_key or _find_run(card_id, tpl["id"], started), "needs_operator",
                    "unverified", "template with no real action (zero fill/click)", card=card_id, tpl=tpl["id"])
        event("park", card_name, "template with no real action (zero fill/click) — parked, streak reset")
        db.commit()
        print(f"⏸ hat-exec: '{card_name}' parked — template with no real action (evidence {shot0 or 'text'})")
        return finish(0)
    shot = latest_proof(started, identity)
    uniq = proof_uniq(shot)
    # A 1-colour white proof = about:blank (bug #191): never tag it done.
    qa_ok, qa_why = proof_qa(shot)
    if qa_ok is False:
        verdict_bad = True
        aa_state = "unverified"
        aa_reason = f"proof QA: {qa_why}"
    if qa_ok is not None:
        event("notice", card_name, f"proof QA {'OK' if qa_ok else 'REJECT'}: {qa_why}")
    if uniq is not None and (uniq <= 3 or uniq < 0):
        verdict_bad = True
        aa_state = aa_state or "unverified"
        aa_reason = f"proof {'unreadable' if uniq < 0 else f'blank (uniq={uniq})'}" + (
            f" · {aa_reason}" if aa_reason else "")

    if rc == 0 and not parked and not verdict_bad:
        proof = {"via": "exec", "run_id": run_key, "template": tpl["id"], "identity": identity, "exit": 0,
                 "parked": False, "proof_file": shot, "proof_uniq": uniq, "proof_qa": qa_why,
                 "verdict": aa_state or "verified", "reason": aa_reason, "at": now_iso()}
        # Option A (9 Dec): sites whose compositor is pegged cannot be screenshotted
        # (CITIZENS). Evidence = the aa progress snapshot/text; an empty image proof does NOT
        # block (proof_qa None, uniq None) — as long as the verdict is real.
        if not shot:
            proof["text_proof"] = (raw or "")[-500:]
            proof["proof_mode"] = "text"
            event("notice", card_name, "text proof (no screenshot): the page cannot be captured")
        # The workspace is created only here: a successful run = an artifact worth storing.
        ws_dir, project_id = ensure_workspace(db, card_id, card_name)
        if ws_dir:
            event("notice", card_name, f"workspace: {ws_dir} (project {project_id})")
            proof["workspace"] = ws_dir
        ws_copy = copy_proof_to_workspace(db, card_id, shot)
        if ws_copy:
            proof["workspace_copy"] = ws_copy
        # A one-shot project is closed immediately (operator rule, 2 Dec): a campaign with
        # no daily task/quest must not hang in Garapan.
        why_close = ""
        if _is_repeatable(tpl, card_name):
            # Repeating card: status STAYS acc (the cooldown gate sets the rhythm),
            # the project stays active, and outcome records the next schedule.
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
            # Done-only = leave the daily lane (in case it was wrongly placed there).
            db.execute("UPDATE opportunities SET status='done', outcome='auto-exec complete', "
                       "reward='', proof_json=?, updated_at=?, queue='card' WHERE id=?",
                       (json.dumps(proof, separators=(",", ":")), now_iso(), card_id))
        # P4 (7 Dec): mark aa_sync if this quest has a bridge (the card already
        # finished via semi). Auto-sync (aa-sync-runs) checks status 'done_attached' →
        # so the same run never processes this card twice (anti double-close
        # semi↔auto). INSERT OR IGNORE: if aa_sync points at ANOTHER card (radar),
        # leave it; UPDATE only the row whose opp matches.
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
        event("done", card_name, f"template {tpl['id']} succeeded · proof {shot or '-'}")
        db.commit()
        print(f"✅ hat-exec: '{card_name}' finished via {tpl['id']} (proof {shot or '-'})"
              + (f" · daily, cooldown {tpl.get('cooldown_h')}h" if _is_repeatable(tpl, card_name) else ""))
        return finish(0)
    if rc == 0 and parked:
        # G2: parked at a manual step = needs an operator's hand, and that ticket will not
        # finish on its own. The card used to be left `acc`, so the 15m cron repeated
        # the same browser run up to 96x/day with no result. Return it to `new`
        # (once) so the next attempt is the operator's decision.
        db.execute("UPDATE opportunities SET status='new', updated_at=? "
                   "WHERE id=? AND status='acc'", (now_iso(), card_id))
        event("park", card_name, f"template {tpl['id']} parked at a manual step — card back to Peluang (new), needs an operator")
        _lesson_after(card_id, tpl["id"], "needs_operator", started)
        db.commit()
        print(f"⏸ hat-exec: '{card_name}' parked at a manual step — card back to new, not retried automatically")
        return finish(0)  # a park is a valid outcome, not a failure
    if rc == 0 and verdict_bad:
        # aa finished running but its verdict is not success (unverified/failed) while the
        # exit code is 0. The card STAYS queued, the streak rises, and the reason is recorded —
        # never tag it done. That is what made card #19 falsely finished.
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
            event("park", card_name, f"{STREAK_PARK}x failed — executor parked, waiting for an operator")
        db.commit()
        print(f"🚨 hat-exec: '{card_name}' NOT verified ({label}) — card stays queued. {aa_reason}")
        return finish(1)
    # aa can exit with a code other than 10 when a Gate is thrown inside a step
    # (e.g. wallet connect: rc=2 + text "approval #73 required"). That is NOT an ordinary
    # failure — treat it as a gate so the card stops at needs_operator.
    if rc not in (0, 10, 99) and ("approval needed" in raw or "approval #" in raw or "aa gate approve" in raw):
        rc = 10
    if rc == 10:
        _finish_run(run_key or _find_run(card_id, tpl["id"], started), "needs_operator", "gate", "needs operator approval", card=card_id, tpl=tpl["id"])
        _lesson_after(card_id, tpl["id"], "needs_operator", started)
        event("gate", card_name, f"needs operator approval (exit 10) — {raw[-200:]}")
        # 8 Dec bug: the gate verdict left the card in acc → the next tick repeated
        # the same run (Mulle 3x in 10 minutes). Park until the operator approves.
        db.execute("UPDATE opportunities SET status='needs_operator', outcome=?, updated_at=?"
                   " WHERE id=? AND status='acc'",
                   ("needs approval: " + (raw or "")[-140:], now_iso(), card_id))
        db.commit()
        print(f"🚨 hat-exec: card '{card_name}' needs approval (exit 10). See aa gate list.")
        return finish(0)
    if rc == 99:
        _finish_run(run_key or _find_run(card_id, tpl["id"], started), "killed", "killed", "KILL switch", card=card_id, tpl=tpl["id"])
        _lesson_after(card_id, tpl["id"], "failed", started)
        event("kill", card_name, "aa returned exit 99 — KILL switch active on the aa side")
        print("🚨 hat-exec: aa exit 99 (KILL) — execution stopped. Check ~/.airdrop-agent/KILL")
        return finish(1)

    # A browser lock collision (a manual `aa quest run` in progress) is not a
    # card failure: skip the tick, do not raise the streak, the card stays queued.
    if rc != 0 and "browser dipakai proses lain" in (raw or "").lower():
        event("notice", card_name, "runner busy (another aa process) — tick skipped, card stays queued")
        db.commit()
        print(f"⏭ hat-exec: card '{card_name}' skipped — browser held by another process")
        return finish(0)

    # rc 2 (denied) / 3 (fail) / import failed — the streak rises, the card stays queued
    fails += 1
    set_setting("exec_fail_streak", str(fails))
    set_setting("exec_fail_at", now_iso())
    _finish_run(run_key or _find_run(card_id, tpl["id"], started), "failed", "failed", raw[-200:], card=card_id, tpl=tpl["id"])
    _lesson_after(card_id, tpl["id"], "failed", started)
    feedback_write(db, tpl["id"], {"kind": "run", "exit": rc, "reason": raw[-300:]})
    event("fail", card_name, f"exit {rc} · streak {fails}/{STREAK_PARK} · {raw[-300:]}")
    # Blockers that will NOT resolve on their own (captcha / email OTP) → park honestly
    # at needs_operator, do not repeat 3x/day. LoopLabs, 8 Dec: Turnstile held the
    # submit, the OTP never arrived, every tick burned 420 s.
    low = raw.lower()
    if ("captcha" in low or "otp tidak ditemukan" in low or "email otp" in low
            or "sign in" in low or "log in" in low or "login required" in low):
        db.execute("UPDATE opportunities SET status='needs_operator', outcome=?, updated_at=?"
                   " WHERE id=?", ("Manual blocker (captcha/OTP/login): " + raw[-160:], now_iso(), card_id))
        set_setting("exec_fail_streak", "0")
        event("park", card_name, "needs an operator (captcha/OTP/login) — card parked at needs_operator")
        db.commit()
        print(f"⏸ hat-exec: '{card_name}' parked at needs_operator (captcha/OTP/login)")
        return finish(0)
    if fails >= STREAK_PARK:
        event("park", card_name, f"{STREAK_PARK}x failed — executor parked, waiting for an operator")
    db.commit()
    print(f"🚨 hat-exec: '{card_name}' FAILED (exit {rc}, streak {fails}/{STREAK_PARK}) — {raw[-160:]}")
    return finish(1)


if __name__ == "__main__":
    from hat_common import mark
    try:
        rc = main()
        mark("exec", rc == 0, f"rc={rc}")
        sys.exit(rc)
    except Exception as e:  # noqa: BLE001 — cron boundary: a crash must become an alarm, not a silent traceback
        import traceback; traceback.print_exc()
        print(f"🚨 hat-exec CRASH: {type(e).__name__}: {e}")
        mark("exec", False, f"crash {type(e).__name__}")
        sys.exit(1)
