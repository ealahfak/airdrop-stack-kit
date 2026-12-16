"""Izin wallet per-origin — seperti MetaMask: connect sekali, kunjungan berikutnya
wallet sudah "terhubung" tanpa dialog.

Kenapa ada: provider yang kita suntik dulu menjawab `eth_accounts` dengan `[]` di
setiap page-load baru (conf.connected mulai False). Situs yang login-nya client-side
(wagmi menyimpan `wagmi.store` di localStorage, nol cookie — kasus kartu #20) jadi
logout setiap reload: pengguna kembali melihat "Sign in". Wallet sungguhan mengingat
izin per origin, jadi yang salah adalah provider kita, bukan situsnya.

Store = JSON polos (~/.airdrop-agent/wallet_permissions.json), kunci `<identity>|<origin>`,
nilai {address, ts}. Isinya hanya alamat publik + timestamp; nol rahasia.
Revoke: hapus entri (atau seluruh file) — sama seperti "clear site permission".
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
    except Exception:  # noqa: BLE001 — file rusak = tidak ada izin (fail-closed)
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
