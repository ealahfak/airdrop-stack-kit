"""Budget per template: cap ERC20 yang menyesuaikan kartu, tanpa angka manual.

Aturan tunggal (RANCANGAN-budget-fleksibel-20261216.md §3): baseline HANYA lahir dari run
yang sudah di-ACC operator. Halaman tidak pernah bisa menaikkan batas sendiri, dan plafon
chain di policy.yaml (`max_tx_token`/`max_daily_token`) selalu menang.

Dipakai: `quest/runner.run()` memanggil `activate(q)` tiap quest; `wallet/send._precheck()`
memanggil `verdict()` sebelum tanda tangan, dan `learn()` hanya setelah gate di-ACC.
"""
from __future__ import annotations

import json
import os
import time

from . import config
from .log import get_logger

log = get_logger("budget")

FILE = config.DATA_DIR / "template_budget.json"
FACTOR = 1.5          # baseline 5 unit → auto sampai 7.5
TTL_DAYS = 30

_state: dict | None = None   # {"id": <quest id>, "budget": {...}} — proses = satu quest


def activate(q: dict) -> None:
    """Pasang budget template aktif. Tanpa blok `budget:` → mati (perilaku lama)."""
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
        return None          # timestamp rusak = tidak ada baseline, jangan percaya
    return e if age <= TTL_DAYS else None


def verdict(token: str, amount: int, decimals: int) -> tuple[str, str]:
    """('auto'|'gate'|'deny', alasan) untuk nominal yang diminta halaman."""
    st = _state
    if not st:
        return "auto", ""
    b = st["budget"]
    want = str(b.get("token") or "")
    if want and want.lower() != token.lower():
        return "gate", f"template hanya berwenang untuk token {want}"
    mode = str(b.get("approve_max", "auto")).lower()
    if mode != "auto":
        cap = int(float(mode) * 10 ** decimals)
        if amount > cap:
            return "deny", f"di atas budget template {mode} unit"
        return "auto", f"≤ budget template {mode} unit"
    e = _entry(st["id"], token)
    if not e:
        return "gate", "baseline belum ada — ACC pertama menetapkan batas"
    base = int(float(e.get("amount", 0)) * 10 ** decimals)
    if amount <= int(base * FACTOR):
        return "auto", f"≤ baseline {e['amount']:g} unit ×{FACTOR:g}"
    return "gate", f"di atas baseline {e['amount']:g} unit ×{FACTOR:g}"


def learn(token: str, amount: int, decimals: int) -> None:
    """Catat nominal yang BARU SAJA di-ACC operator sebagai baseline template ini."""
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
