"""Per-template budget: an ERC20 cap that adapts to the card, with no manual figures.

Single rule (RANCANGAN-budget-fleksibel-20261216.md §3): a baseline is born ONLY from a run
the operator already ACC'd. The page can never raise its own limit, and the chain ceiling
in policy.yaml (`max_tx_token`/`max_daily_token`) always wins.

Wiring: `quest/runner.run()` calls `activate(q)` per quest; `wallet/send._precheck()`
calls `verdict()` before signing, and `learn()` only after a gate is ACC'd.
"""
from __future__ import annotations

import json
import os
import time

from . import config
from .log import get_logger

log = get_logger("budget")

FILE = config.DATA_DIR / "template_budget.json"
FACTOR = 1.5          # baseline 5 units → auto up to 7.5
TTL_DAYS = 30

_state: dict | None = None   # {"id": <quest id>, "budget": {...}} — one process = one quest


def activate(q: dict) -> None:
    """Install the active template budget. No `budget:` block → off (legacy behaviour)."""
    global _state
    b = q.get("budget")
    _state = {"id": q.get("id"), "budget": b} if isinstance(b, dict) and b else None


def clear() -> None:
    global _state
    _state = None


def active() -> dict | None:
    return _state


def _load() -> dict:
    try:
        return json.loads(FILE.read_text())
    except (OSError, ValueError):
        return {}


def _save(data: dict) -> None:
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True, default=str))
    os.chmod(tmp, 0o600)
    tmp.replace(FILE)


def _entry(qid: str, token: str) -> dict | None:
    e = (_load().get(qid) or {}).get(token.lower())
    if not e:
        return None
    try:
        age = (time.time() - time.mktime(time.strptime(e.get("seen_at", ""), "%Y-%m-%dT%H:%M:%SZ"))) / 86400
    except ValueError:
        return None          # broken timestamp = no baseline, do not trust it
    return e if age <= TTL_DAYS else None


def verdict(token: str, amount: int, decimals: int) -> tuple[str, str]:
    """('auto'|'gate'|'deny', reason) for the amount the page asked for."""
    st = _state
    if not st:
        return "auto", ""
    b = st["budget"]
    want = str(b.get("token") or "")
    if want and want.lower() != token.lower():
        # 'berwenang' kept verbatim: asserted by tests/test-budget.py (§6.4).
        return "gate", f"template is only authorised (berwenang) for token {want}"
    mode = str(b.get("approve_max", "auto")).lower()
    if mode != "auto":
        cap = int(float(mode) * 10 ** decimals)
        if amount > cap:
            return "deny", f"above the template budget of {mode} units"
        return "auto", f"≤ template budget of {mode} units"
    e = _entry(st["id"], token)
    if not e:
        return "gate", "no baseline yet — the first ACC sets the limit"
    base = int(float(e.get("amount", 0)) * 10 ** decimals)
    if amount <= int(base * FACTOR):
        return "auto", f"≤ baseline {e['amount']:g} unit ×{FACTOR:g}"
    return "gate", f"above baseline {e['amount']:g} units ×{FACTOR:g}"


def learn(token: str, amount: int, decimals: int) -> None:
    """Record the amount the operator JUST ACC'd as this template's baseline."""
    st = _state
    if not st:
        return
    data = _load()
    per = data.setdefault(st["id"], {})
    prev = per.get(token.lower()) or {}
    per[token.lower()] = {"amount": amount / 10 ** decimals, "decimals": decimals,
                          "runs": int(prev.get("runs") or 0) + 1,
                          "seen_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    _save(data)
