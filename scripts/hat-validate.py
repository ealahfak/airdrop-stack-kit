#!/usr/bin/python3
"""hat-validate.py — validation gate for `valid` cards before they enter the `acc` queue.

Deterministic, ZERO LLM. Four requirements (all must be ✓ for the `ready` verdict):

  1. template     — a YAML in QUEST_DIR matching by base domain + env
  2. template_ok  — `aa quest validate <id>` exit 0 AND the template has a `verify:` block
  3. page         — the card URL returns HTTP < 400, not a Cloudflare/JS challenge
  4. identity     — if the template needs a wallet, the `wallet address <label>` wrapper works

Writes the result to settings `validate:<id>` (JSON), releases `validate_busy`, records
`exec_events` kind=gate (detail prefixed with "validate"). NEVER changes the card `status` — promotion to
`acc` stays the operator's decision (the "Move to queue" button).

Usage:
  hat-validate.py --id 49
  hat-validate.py --id 49 --json
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

HOME = Path.home()
AA_BIN = os.environ.get("HAT_AA_BIN", str(Path("aa")))
def _quest_dir() -> Path:
    """HAT_QUEST_DIR → HAT_AA_HOME/quests → ~/.airdrop-agent/quests.

    It used to default straight to $HOME/.airdrop-agent/quests, so an install in
    data/aa-home validated an empty folder (16 Dec audit, P0 #7).
    """
    if os.environ.get("HAT_QUEST_DIR"):
        return Path(os.environ["HAT_QUEST_DIR"])
    if os.environ.get("HAT_AA_HOME"):
        return Path(os.environ["HAT_AA_HOME"]) / "quests"
    return Path.home() / ".airdrop-agent" / "quests"


QUEST_DIR = _quest_dir()
DB_PATH = os.environ.get("HAT_DB", str(Path("data/airdrop.db")))
WM_BIN = os.environ.get("HAT_WM_BIN", str(Path("vendor/wallet-management/src/wallet")))
WM_LABEL = os.environ.get("HAT_WM_LABEL", "executor1")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/139.0.0.0 Safari/537.36")


# ---------- template matching (mirrors scripts/hat-exec.py) ----------
def host_of(url: str) -> str:
    h = (urlparse(url).hostname or "").lower()
    for prefix in ("www.", "app.", "dapp."):
        if h.startswith(prefix):
            h = h[len(prefix):]
    return h


def env_of(host: str) -> str:
    labels = (host or "").split(".")
    for name in ("testnet", "devnet", "staging", "sepolia"):
        if name in labels:
            return name
    return "mainnet"


def verify_block(d: dict) -> bool:
    """Does the template have a top-level `verify:` block?

    BUG (14 Dec audit, F-08): it used to check `"verify:" in read_text()` — a raw
    substring. A template with no verify at all still passed if the word "verify:"
    appeared in a comment, inside an `eval` string, or in a `url` value. Now
    it is read from the parsed YAML; an empty `verify:` (None) still counts as
    having a block (validating its content is `aa quest validate`'s job).
    """
    if "verify" not in d:
        return False
    return d["verify"] is not False


def load_templates() -> list[dict]:
    out: list[dict] = []
    if not QUEST_DIR.is_dir():
        return out
    try:
        import yaml  # noqa: PLC0415  (system python3 ships pyyaml)
    except Exception as exc:  # pragma: no cover
        print(f"YAML FAILED: {exc}", file=sys.stderr)
        return out
    for p in sorted(QUEST_DIR.glob("*.yaml")):
        # Match hat-exec: backups & hidden files are not live templates.
        # Without this filter, `hat-validate --id N` can "find" a template from a
        # quarantined .bak copy (e.g. a quest deliberately disabled).
        if p.name.startswith(".") or ".bak" in p.name:
            continue
        try:
            d = yaml.safe_load(p.read_text(errors="replace")) or {}
        except Exception:
            continue
        if not isinstance(d, dict) or not d.get("id"):
            continue
        host = host_of(str(d.get("url") or ""))
        has_manual = bool(d.get("manual"))
        steps = d.get("steps") or []
        for st in steps if isinstance(steps, list) else []:
            if isinstance(st, dict) and "manual" in st:
                has_manual = True
        out.append({
            "id": str(d["id"]), "host": host, "env": env_of(host),
            "path": str(p), "verify": verify_block(d),
            "manual": has_manual, "url": str(d.get("url") or ""),
            "raw": p.read_text(errors="replace"),
        })
    return out


SOCIAL = {"discord.com", "discord.gg", "x.com", "twitter.com", "t.me", "telegram.me",
          "youtube.com", "medium.com", "github.com", "gitbook.io", "notion.so", "linktr.ee"}


def match_template(links: list, templates: list[dict]) -> dict | None:
    """Match per LINK, not per template.

    REAL BUG (3 Dec, card #19): the old loop put templates on the outside, so the
    first template matching ANY ONE link won. Card Site 28 had a discord link
    early in the list → matched `discord-role` (host discord.com) even though its
    primary link was testnet.site-c.example. Now: non-social links are tried first, and
    the winner is the template matching that MAIN link.
    """
    hosts = [h for h in (host_of(u) for u in links if isinstance(u, str)) if h]
    if not hosts:
        return None
    primary = [h for h in hosts if not any(h == s or h.endswith("." + s) for s in SOCIAL)]
    for ch in (primary or hosts):
        for tpl in templates:
            th = tpl["host"]
            if not th:
                continue
            if (ch == th or ch.endswith("." + th)) and env_of(ch) == tpl["env"]:
                return tpl
    return None


ONCHAIN_STEPS = {"tx", "deploy", "faucet"}  # `sign` = personal_sign (SIWE), not a balance TX


def is_onchain(tpl: dict) -> bool:
    """A quest touches balance/chain if the template has an on-chain step or a `chain:` key.

    The mainnet gate may only hold back quests that USE mainnet balance (tx/deploy/
    faucet/sign, or chain:). Form/social/waitlist quests without a chain NEVER
    touch balance → not gated. This re-enforces the operator's 7 Dec decision:
    "The mainnet gate is only for TXs that use a mainnet balance."
    """
    steps = re.findall(r"^\s*-\s*([a-z_]+)\s*:", tpl.get("raw", ""), re.M)
    # `chain:` TOP-LEVEL only (column 0). `wallet: {chain: x}` = a connection chain
    # choice, not a transaction — 7 Dec bug: the regex `^\s*chain` caught it too
    # so a wallet-only template (Mullis) was blocked as on-chain mainnet.
    return bool(set(steps) & ONCHAIN_STEPS) or bool(
        re.search(r"^chain\s*:", tpl.get("raw", ""), re.M)
    )


def check_mainnet(tpl: dict, allow_main: bool) -> tuple[bool, str]:
    """Mainnet gate: only TXs that spend mainnet balance (tx/deploy/faucet/chain:).

    Form/social/waitlist/points on a mainnet domain are NOT gated (operator
    decision, 7 Dec). `sign` (personal_sign / SIWE) is NOT gated: a message, not a balance TX.
    """
    if tpl.get("env") != "mainnet":
        return True, "not mainnet"
    if not is_onchain(tpl):
        return True, "mainnet non-chain (form/social/points) — does not touch balance"
    if allow_main:
        return True, "mainnet on-chain allowed (allow_mainnet=1)"
    return False, "on-chain mainnet quest blocked (allow_mainnet=false)"


# ---------- individual checks ----------
# "View page" templates (goto/assert/screenshot) pass the 4 structural checks but do zero work:
# the first run goes straight to `verified:claimed` only because the page text contains done_marker.
# That is a falsely finished card — exactly the bug class this gate exists to prevent.
# `click_optional` is DELIBERATELY excluded: an optional click means the page may lack the
# button, so a template could "pass" without a single real action (bug #191 Litva).
# Required actions must be non-optional; click_optional stays valid as a supporting step.
ACTION_VERBS = {"click", "click_topmost", "accept_terms", "dismiss_overlays",
                "fill", "form", "wallet", "switch", "follow",
                "like", "retweet", "post", "join", "react", "type", "press", "select",
                "eval", "faucet", "tx", "deploy", "checkin", "upload", "sign", "api",
                "if_text"}


def custom_verbs() -> set[str]:
    """A custom step (~/.airdrop-agent/steps/*.py) is also a real action.

    Quests whose work goes through an SDK/HTTP (ASCI: wallet+deploy+send via node SDK)
    have zero built-in verbs — they were once judged "not a quest" even though their
    custom step did the entire task.
    """
    d = Path(os.environ.get("HAT_AA_HOME") or (Path.home() / ".airdrop-agent")) / "steps"
    return {p.stem for p in d.glob("*.py") if not p.stem.startswith("_")} if d.is_dir() else set()


def check_action(tpl: dict) -> tuple[bool, str]:
    steps = re.findall(r"^\s*-\s*([a-z_]+)\s*:", tpl.get("raw", ""), re.M)
    acts = sorted(set(steps) & (ACTION_VERBS | custom_verbs()))
    if not acts:
        if "click_optional" in steps:
            return False, "template only has optional clicks (zero required actions) — not a quest"
        return False, "template with no action (only goto/assert/screenshot) — not a quest"
    return True, "actions: " + ", ".join(acts[:4])

DURABLE_VERBS = {"tx", "deploy", "sign", "faucet"}


def check_durability(tpl: dict) -> tuple[bool, str]:
    """Wallet-connect counts as durable if evidence SURVIVES on a new page.

    Three valid paths:
      a) there is an on-chain/signature action (tx/deploy/sign/faucet) — state on chain;
      b) the template RE-navigates after `wallet:` — verify runs on the
         new page, so "still logged in after reload" is really tested (Numera #20:
         client-side wagmi login, zero cookies, durable once the provider remembers
         the per-origin permission);
      c) the author declares it knowingly via `allow_non_durable: true`.

    Without one of these, the wallet pill in the same session is only memory — exactly the
    false run that marked #20 finished while it logged out on reload.
    """
    raw = tpl.get("raw", "")
    steps = re.findall(r"^\s*-\s*([a-z_]+)\s*:", raw, re.M)
    if "wallet" not in steps:
        return True, "no wallet"
    durable = sorted(set(steps) & DURABLE_VERBS)
    if durable:
        return True, "durable: " + ", ".join(durable)
    after = steps[steps.index("wallet") + 1:]
    if "goto" in after:
        return True, "durable: reload-check after wallet"
    if re.search(r"^\s*allow_non_durable:\s*true\s*$", raw, re.M | re.I):
        return True, "non-durable explicitly allowed"
    return False, "wallet connect only — status lost after reload (not durable)"


TERMINAL_MARKERS = (
    "whitelist is closed", "registration is closed", "registrations are closed",
    "registration closed", "mint has ended", "mint ended", "airdrop has ended",
    "campaign has ended", "no longer accepting", "applications are closed",
)


def check_page(url: str) -> tuple[bool, str]:
    if not url:
        return False, "card without a link"
    # The card URL comes from a channel link (untrusted) → block internal targets.
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from hat_common import url_public

        ok_url, why = url_public(url)
    except Exception as exc:  # noqa: BLE001 — guard missing = do not open the page
        return False, f"URL guard unavailable ({type(exc).__name__})"
    if not ok_url:
        return False, f"URL rejected: {why}"
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,*/*"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            code = r.status
            body = r.read(4000).decode("utf-8", "replace").lower()
    except urllib.error.HTTPError as e:
        return (False, f"HTTP {e.code}") if e.code >= 400 else (True, f"HTTP {e.code}")
    except Exception as exc:
        return False, f"failed to open: {type(exc).__name__}"
    if code >= 400:
        return False, f"HTTP {code}"
    if "just a moment" in body or "cf-challenge" in body or "enable javascript and cookies" in body:
        return False, "Cloudflare/JS challenge"
    # Terminal page (Uncommonz, 8 Dec: form gone, "The whitelist is closed").
    # A 'blocked' prestate used to be considered normal → a dead template still passed `ready`.
    for m in TERMINAL_MARKERS:
        if m in body:
            return False, f"terminal page: \"{m}\" — form already closed"
    return True, f"HTTP {code}"


def check_template_ok(quest_id: str, tpl: dict) -> tuple[bool, str]:
    if not tpl.get("verify"):
        return False, "template without a verify: block"
    if tpl.get("manual"):
        return False, "template has manual steps: (must be done by a human)"
    if not Path(AA_BIN).exists():
        return False, "aa missing"
    try:
        p = subprocess.run([AA_BIN, "quest", "validate", quest_id],
                           capture_output=True, text=True, timeout=90)
    except Exception as exc:
        return False, f"aa error: {type(exc).__name__}"
    if p.returncode != 0 and "quest not found" in (p.stdout + p.stderr):
        # The YAML file is live but not in the aa DB cache — import, then retry once.
        subprocess.run([AA_BIN, "quest", "import", str(tpl.get("path", ""))],
                       capture_output=True, text=True, timeout=120)
        p = subprocess.run([AA_BIN, "quest", "validate", quest_id],
                           capture_output=True, text=True, timeout=90)
    if p.returncode != 0:
        tail = (p.stderr or p.stdout or "").strip().splitlines()
        return False, f"aa exit {p.returncode}: {(tail[-1] if tail else '')[:120]}"
    return True, "aa quest validate ok"


def check_identity(tpl: dict, label: str = "") -> tuple[bool, str]:
    needs_wallet = bool(re.search(r"^\s*-\s*wallet:|wallet:\s*\w", tpl.get("raw", ""), re.M))
    if not needs_wallet:
        return True, "no wallet"
    if not Path(WM_BIN).exists():
        return False, "wallet wrapper missing"
    # Keystore labels are CASE-SENSITIVE ("Executor1", not "executor1") — try the
    # label from settings first, then its capitalized variant, then give up.
    tries = [label or WM_LABEL, (label or WM_LABEL).capitalize(), (label or WM_LABEL).upper()]
    seen, last = set(), ""
    for lab in tries:
        if lab in seen:
            continue
        seen.add(lab)
        try:
            p = subprocess.run([WM_BIN, "address", lab], capture_output=True, text=True, timeout=30)
        except Exception as exc:
            return False, f"wallet error: {type(exc).__name__}"
        if p.returncode == 0:
            return True, f"wallet {lab} ok"
        last = f"wallet {lab} failed (exit {p.returncode})"
    return False, last


# ---------- chain & prestate (lessons from 5 cards, 7 Dec) ----------
POLICY = Path(os.environ.get("HAT_AA_HOME", str(HOME / ".airdrop-agent"))) / "policy.yaml"
AA_PY = os.environ.get("HAT_AA_PY", str(Path("python3")))
PRESTATE_BIN = Path(os.environ.get("HAT_PRESTATE_BIN",
                                   str(Path(__file__).resolve().parent / "hat-prestate.py")))
CHAIN_STEPS = {"tx", "deploy", "faucet"}
CHAIN_MAP = Path(os.environ.get("HAT_AA_HOME", str(HOME / ".airdrop-agent"))) / "chain_map.json"


def resolve_auto_chain(url: str) -> str:
    """Mirror aa `_chain_auto`: host → chain_map.json, no entry = sepolia (testnet)."""
    try:
        mapping = json.loads(CHAIN_MAP.read_text())
    except Exception:  # noqa: BLE001
        mapping = {}
    host = (urlparse(url).hostname or "").lower()
    return str(mapping.get(host) or "").strip() or "sepolia"



def policy_chains() -> dict:
    """chain → testnet flag, read from the RUNTIME policy (not hardcoded)."""
    try:
        import yaml  # noqa: PLC0415
        cfg = yaml.safe_load(POLICY.read_text()) or {}
        return {str(k): bool((v or {}).get("testnet")) for k, v in (cfg.get("chains") or {}).items()}
    except Exception:  # noqa: BLE001 — unreadable policy = empty list
        return {}


def check_chain(tpl: dict, allowed: dict, allow_main: bool) -> tuple[bool, str]:
    """`chain:` must be known to the policy; tx/deploy/faucet require an explicit chain.

    Litva, 4 Dec: `aa quest validate` said "valid, errors:[]", runtime exit 3
    with the chain-not-configured error. This check closes it before the queue.
    """
    steps = re.findall(r"^\s*-\s*([a-z_]+)\s*:", tpl.get("raw", ""), re.M)
    needs = bool(set(steps) & CHAIN_STEPS)
    m = re.search(r"^chain\s*:\s*([^\s#]+)", tpl.get("raw", ""), re.M)
    if not m:
        if needs:
            return False, "on-chain step without an explicit chain (ambiguous: default sepolia)"
        return True, "no chain"
    c = m.group(1).strip().strip("\"'")
    if c.lower() == "auto":
        # aa resolves it via chain_map (sepolia testnet fallback) — not mainnet.
        c = resolve_auto_chain(tpl.get("url") or "")
        if c not in allowed:
            return False, f"chain auto → '{c}' not in policy"
        if not allowed[c] and not allow_main:
            return False, f"chain auto → '{c}' mainnet (allow_mainnet=false)"
        return True, f"chain auto → {c} {'testnet' if allowed[c] else 'allowed'}"
    if c not in allowed:
        return False, f"chain '{c}' not in policy"
    if not allowed[c] and not allow_main:
        return False, f"chain '{c}' mainnet (policy testnet=false, allow_mainnet=false)"
    return True, f"chain {c} {'testnet' if allowed[c] else 'mainnet allowed'}"


def check_wallet_chain(tpl: dict, allowed: dict) -> tuple[bool, str]:
    """The chain inside `wallet:` must be known to the policy; testnet on a mainnet domain = warning.

    7 Dec lesson: the builder prompt already banned random chains, but the LLM still wrote
    `wallet: {chain: litva-testnet}` on a mainnet site. Prompt rules alone are not enough.
    This does NOT block (a wallet connection spends no balance) — but it is visible.
    """
    raw = tpl.get("raw", "")
    chain = ""
    lines = raw.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"^\s*-\s*wallet:\s*\{(.*)\}", line)
        if m:
            m2 = re.search(r"chain\s*:\s*([^,}\s]+)", m.group(1))
            if m2:
                chain = m2.group(1).strip("'\"")
            break
        if re.match(r"^\s*-\s*wallet:\s*$", line):
            for nxt in lines[i + 1:i + 5]:
                m2 = re.match(r"^\s+chain\s*:\s*([^\s#]+)", nxt)
                if m2:
                    chain = m2.group(1).strip("'\"")
                    break
            break
    if not chain:
        return True, "wallet without an explicit chain"
    if chain not in allowed:
        return False, f"wallet chain '{chain}' not in policy"
    if tpl.get("env") == "mainnet" and allowed[chain]:
        return True, f"warning: wallet connects to '{chain}' (testnet) on a mainnet site — connection only, no funds"
    return True, f"wallet chain {chain}"


def check_prestate(tpl: dict, url: str) -> tuple[bool, str]:
    """verify must NOT already be 'verified' on the landing page, before any step runs.

    Live evidence, 7 Dec: `citizenx-wl-check` → verified on landing = the card could
    close without any action (the runner uses no baseline for verify.js).
    Infra failure (timeout/browser) = NOT checked, not a block.
    """
    if not Path(AA_PY).exists() or not PRESTATE_BIN.exists():
        return True, "prestate not checked (helper missing)"
    env = {**os.environ, "BROWSER_SEPARATE_PROFILES": "1", "BROWSER_HEADLESS": "1"}
    cmd = [AA_PY, str(PRESTATE_BIN), "--template", str(tpl.get("path", "")), "--url", url]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=150, env=env)
    except subprocess.TimeoutExpired:
        return True, "prestate not checked (timeout 150s)"
    if p.returncode != 0:
        return True, f"prestate not checked (exit {p.returncode})"
    try:
        d = json.loads((p.stdout or "").strip().splitlines()[-1])
    except Exception:  # noqa: BLE001
        return True, "prestate not checked (output not JSON)"
    st = str(d.get("state") or "").lower()
    term = d.get("terminal") or []
    if term:
        return False, f"terminal page: \"{term[0]}\" — form/quest already closed"
    if st == "verified":
        return False, "verify already 'verified' before any action — template without real evidence"
    if st == "failed":
        return True, "prestate blocked (acceptable when the gate really must be crossed): " + str(d.get("reason") or "")[:80]
    return True, f"prestate {st or 'unknown'} — not claimed yet"


# ---------- DB ----------
def set_setting(conn: sqlite3.Connection, key: str, val: str) -> None:
    conn.execute("INSERT INTO settings(key,value) VALUES(?,?) "
                 "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, val))
    conn.commit()


def get_setting(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row[0] if row else None


def release_busy(conn: sqlite3.Connection, card_id: int) -> None:
    raw = get_setting(conn, "validate_busy")
    cur = {}
    try:
        cur = json.loads(raw) if raw else {}
    except Exception:
        cur = {}
    if cur.get("id") not in (None, card_id):
        return  # lock belongs to another card — do not touch
    set_setting(conn, "validate_busy", json.dumps({"state": "idle"}, ensure_ascii=False))


def log_event(conn: sqlite3.Connection, card: str, detail: str) -> None:
    # kind='validate' is REJECTED by the CHECK constraint (only start/step/done/fail/gate/park/
    # kill/notice) and used to be swallowed by `except: pass` → the validation audit trail vanished.
    # Use 'gate' (semantically it is a gate) + a prefix in the detail; errors go honestly to stderr.
    try:
        conn.execute("INSERT INTO exec_events(at,kind,card,detail) VALUES(?,?,?,?)",
                     (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "gate", card, f"validate {detail}"))
        conn.commit()
    except sqlite3.Error as exc:
        print(f"EVENT FAILED: {exc}", file=sys.stderr)


def self_test() -> int:
    """Prove the durability rules can FAIL, not just stay green."""
    def T(raw: str) -> dict:
        return {"raw": raw}

    cases = [
        ("connect only (no reload) = NOT durable",
         T("steps:\n  - goto: x\n  - wallet: {connect: true}\n  - screenshot: a\n"), False),
        ("reload after wallet = durable",
         T("steps:\n  - goto: x\n  - wallet: {connect: true}\n  - goto: x\n"), True),
        ("goto BEFORE wallet does not count",
         T("steps:\n  - goto: x\n  - wallet: {connect: true}\n"), False),
        ("tx = durable",
         T("steps:\n  - tx: {}\n  - wallet: {connect: true}\n"), True),
        ("explicit allow_non_durable = allowed",
         T("allow_non_durable: true\nsteps:\n  - wallet: {connect: true}\n"), True),
        ("no wallet = not relevant",
         T("steps:\n  - click: x\n"), True),
    ]
    ok = True
    for name, tpl, want in cases:
        got, why = check_durability(tpl)
        good = got is want
        ok = ok and good
        print(f"{'PASS' if good else 'FAIL'} self-test: {name} → {got} ({why})")

    # The mainnet gate is only for quests using mainnet balance (operator
    # decision, 7 Dec). Test both ways: on-chain MUST be True, form/social MUST be False — if
    # this function were always True, every mainnet form would be blocked too (old bug).
    oc_cases = [
        ("tx = on-chain", T("steps:\n  - tx: {}\n"), True),
        ("deploy = on-chain", T("steps:\n  - deploy: {}\n"), True),
        ("faucet = on-chain", T("steps:\n  - faucet: {}\n"), True),
        ("sign (SIWE) = NOT on-chain", T("steps:\n  - sign: {}\n"), False),
        ("chain: key = on-chain", T("chain: sepolia\nsteps:\n  - click: x\n"), True),
        ("form/click = NOT on-chain", T("steps:\n  - goto: x\n  - form: {a: b}\n  - click: c\n"), False),
        ("wallet connect only = NOT on-chain (zero balance)", T("steps:\n  - wallet: {connect: true}\n"), False),
        ("waitlist = NOT on-chain", T("steps:\n  - fill: {email: a@b.c}\n  - click: submit\n"), False),
        ("nested wallet chain = NOT on-chain", T("steps:\n  - wallet:\n      chain: sepolia\n  - click: x\n"), False),
    ]
    for name, tpl, want in oc_cases:
        got = is_onchain(tpl)
        good = got is want
        ok = ok and good
        print(f"{'PASS' if good else 'FAIL'} self-test mainnet: {name} → {got}")

    # F-08: the verify block is read from a key, not a text substring.
    vb_cases = [
        ("verify dict = has a block", {"id": "x", "verify": {"kind": "tx"}}, True),
        ("verify: true = has a block", {"id": "x", "verify": True}, True),
        ("verify: empty = counted as having a block", {"id": "x", "verify": None}, True),
        ("no verify = REJECT", {"id": "x", "steps": []}, False),
        ("word verify: only inside eval = REJECT", {"id": "x", "steps": [{"eval": "return 'verify:'"}]}, False),
    ]
    for name, tpl, want in vb_cases:
        got = verify_block(tpl)
        good = got is want
        ok = ok and good
        print(f"{'PASS' if good else 'FAIL'} self-test verify-block: {name} → {got}")

    # Chain: known to the policy + testnet; tx without a chain = reject (ambiguous).
    allowed = {"sepolia": True, "giva-sepolia": True, "bnb": False}
    ch_cases = [
        ("no chain & no tx = OK", T("steps:\n  - click: x\n"), True),
        ("tx without chain = REJECT", T("steps:\n  - tx: {}\n"), False),
        ("deploy without chain = REJECT", T("steps:\n  - deploy: {}\n"), False),
        ("known testnet chain = OK", T("chain: sepolia\nsteps:\n  - tx: {}\n"), True),
        ("unknown chain = REJECT", T("chain: eth-mainnet\nsteps:\n  - tx: {}\n"), False),
        ("mainnet chain + lock = REJECT", T("chain: bnb\nsteps:\n  - tx: {}\n"), False),
        ("chain: auto → sepolia default = OK", T("chain: auto\nsteps:\n  - tx: {}\n"), True),
    ]
    for name, tpl, want in ch_cases:
        got, why = check_chain(tpl, allowed, allow_main=False)
        good = got is want
        ok = ok and good
        print(f"{'PASS' if good else 'FAIL'} self-test chain: {name} → {got} ({why})")
    got, _ = check_chain(T("chain: bnb\nsteps:\n  - tx: {}\n"), allowed, allow_main=True)
    ok = ok and got is True
    print(f"{'PASS' if got else 'FAIL'} self-test chain: mainnet allowed when allow_mainnet=1 → {got}")

    # Mainnet gate: balance TXs blocked, form/points pass; sign is blocked too (permit).
    mn_cases = [
        ("mainnet + tx + lock = REJECT", "mainnet", T("steps:\n  - tx: {}\n"), False, False),
        ("mainnet + form/points = PASS", "mainnet", T("steps:\n  - click: Claim\n"), False, True),
        ("mainnet + sign(SIWE) + lock = PASS", "mainnet", T("steps:\n  - sign: {}\n"), False, True),
        ("mainnet + tx + allow = PASS", "mainnet", T("steps:\n  - tx: {}\n"), True, True),
        ("testnet + tx = PASS (mainnet gate not relevant)", "testnet", T("steps:\n  - tx: {}\n"), False, True),
    ]
    for name, env, raw, allow, want in mn_cases:
        tpl = dict(raw, env=env)
        got, why = check_mainnet(tpl, allow_main=allow)
        good = got is want
        ok = ok and good
        print(f"{'PASS' if good else 'FAIL'} self-test mainnet-gate: {name} → {got} ({why})")

    # Chain inside wallet: unknown = REJECT; testnet on mainnet = warning (it passes).
    wc_cases = [
        ("wallet without chain = OK", "mainnet", T("steps:\n  - wallet: {connect: true}\n"), True),
        ("known wallet chain = OK", "mainnet", T("steps:\n  - wallet:\n      chain: sepolia\n"), True),
        ("unknown wallet chain = REJECT", "mainnet", T("steps:\n  - wallet:\n      chain: mystery-net\n"), False),
        ("known wallet flow chain = OK", "mainnet", T("steps:\n  - wallet: {connect: true, chain: sepolia}\n"), True),
    ]
    for name, env, tpl, want in wc_cases:
        got, why = check_wallet_chain(dict(tpl, env=env), {"sepolia": True, "bnb": False})
        good = got is want
        ok = ok and good
        print(f"{'PASS' if good else 'FAIL'} self-test wallet-chain: {name} → {got} ({why})")
    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--id", type=int)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--quest-dir", action="store_true", help="print the effective QUEST_DIR then exit")
    a = ap.parse_args()
    if a.quest_dir:
        print(QUEST_DIR)
        return 0
    if a.self_test:
        return self_test()
    if not a.id:
        ap.error("--id is required (or --self-test)")

    t0 = time.time()
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.execute("PRAGMA busy_timeout=5000")
    try:
        row = conn.execute(
            "SELECT id,name,status,links_json,quest_type FROM opportunities WHERE id=?", (a.id,)
        ).fetchone()
        if not row:
            print(f"card {a.id} not found", file=sys.stderr)
            return 2
        cid, name, status, links_json, quest_type = row
        try:
            links = json.loads(links_json or "[]")
        except Exception:
            links = [links_json] if links_json else []
        links = [u for u in links if isinstance(u, str)]

        tpl = match_template(links, load_templates())

        checks: dict[str, dict] = {}
        if not tpl:
            checks["template"] = {"ok": False, "why": "no matching template (domain+env)"}
        else:
            checks["template"] = {"ok": True, "why": f"{tpl['id']} ({tpl['env']})"}

        if tpl:
            ok, why = check_template_ok(tpl["id"], tpl)
            checks["template_ok"] = {"ok": ok, "why": why}
            ok, why = check_action(tpl)
            checks["action"] = {"ok": ok, "why": why}
            ok, why = check_durability(tpl)
            checks["durable"] = {"ok": ok, "why": why}
            # The chain must be known to the policy (Litva exit 3) + prestate (false claimed
            # citizenx, 7 Dec). Two deterministic checks, zero LLM.
            allow_main = (get_setting(conn, "allow_mainnet") or "0") == "1"
            ok, why = check_chain(tpl, policy_chains(), allow_main)
            checks["chain"] = {"ok": ok, "why": why}
            ok, why = check_wallet_chain(tpl, policy_chains())
            checks["wallet_chain"] = {"ok": ok, "why": why}
            ok, why = check_prestate(tpl, tpl.get("url") or (links[0] if links else ""))
            checks["prestate"] = {"ok": ok, "why": why}
        else:
            checks["template_ok"] = {"ok": False, "why": "needs a template first"}

        ok, why = check_page(links[0] if links else "")
        checks["page"] = {"ok": ok, "why": why}

        if tpl:
            ok, why = check_identity(tpl, (get_setting(conn, 'wm_label') or ''))
            checks["identity"] = {"ok": ok, "why": why}
        else:
            checks["identity"] = {"ok": False, "why": "not assessed (no template)"}

        if tpl:
            ok, why = check_mainnet(tpl, (get_setting(conn, "allow_mainnet") or "0") == "1")
            checks["mainnet"] = {"ok": ok, "why": why}

        if not tpl:
            verdict = "no_template"
        elif all(c["ok"] for c in checks.values()):
            verdict = "ready"
        else:
            verdict = "blocked"

        payload = {
            "id": cid, "verdict": verdict, "template": tpl["id"] if tpl else None,
            "checks": checks, "ms": int((time.time() - t0) * 1000),
            "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        set_setting(conn, f"validate:{cid}", json.dumps(payload, ensure_ascii=False))
        release_busy(conn, cid)
        bad = [k for k, v in checks.items() if not v["ok"]]
        log_event(conn, name, f"{verdict}" + (f" — {', '.join(bad)}" if bad else ""))

        if a.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(f"[{cid}] {name} → {verdict} ({payload['ms']} ms)")
            for k, v in checks.items():
                print(f"  {'✓' if v['ok'] else '✗'} {k}: {v['why']}")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
