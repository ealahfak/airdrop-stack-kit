"""Per-origin wallet permission — like MetaMask: connect once, and on later visits the
wallet is already "connected" with no dialog.

Why it exists: the provider we inject used to answer `eth_accounts` with `[]` on
every fresh page-load (conf.connected starts False). Sites that log in client-side
(wagmi stores `wagmi.store` in localStorage, zero cookies — the card #20 case) then
log out on every reload: the user is back at "Sign in". A real wallet remembers its
permission per origin, so the fault was our provider, not the site.

Store = plain JSON (~/.airdrop-agent/wallet_permissions.json), key `<identity>|<origin>`,
value {address, ts}. It holds only a public address + timestamp; zero secrets.
Revoke: delete the entry (or the whole file) — just like "clear site permission".
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from .. import config

FILE = config.HOME / "wallet_permissions.json"


def _load() -> dict:
    try:
        data = json.loads(FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001 — broken file = no permission (fail-closed)
        return {}


def _key(identity: str, origin: str) -> str:
    return f"{identity}|{(origin or '').strip().lower()}"


def _save(data: dict) -> None:
    tmp = FILE.with_suffix(f".tmp-{os.getpid()}")
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(FILE)


def grant(identity: str, origin: str, address: str) -> None:
    if not (identity and origin and address):
        return
    data = _load()
    data[_key(identity, origin)] = {"address": address, "ts": int(time.time())}
    _save(data)


def has(identity: str, origin: str) -> bool:
    rec = _load().get(_key(identity, origin))
    return bool(rec and rec.get("address"))


def address(identity: str, origin: str) -> str:
    rec = _load().get(_key(identity, origin)) or {}
    return str(rec.get("address") or "")


def revoke(identity: str, origin: str | None = None) -> int:
    data = _load()
    if origin is None:
        n = sum(1 for k in data if k.startswith(f"{identity}|"))
        data = {k: v for k, v in data.items() if not k.startswith(f"{identity}|")}
    else:
        k = _key(identity, origin)
        n = 1 if k in data else 0
        data.pop(k, None)
    if n:
        _save(data)
    return n
