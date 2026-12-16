"""Tambah chain dari permintaan wallet situs (`wallet_addEthereumChain`).

Alur: validasi spec → overlay wallet-management (`chains_overlay.py add --rpc-check`,
menolak mainnet & RPC tidak cocok) → merge ke policy runtime aa (`policy.yaml`)
supaya `wallet_switchEthereumChain`/signer mengenali chain itu di proses yang sama.

Nol akses kunci: file yang ditulis hanya metadata chain.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from .. import config
from ..log import get_logger

log = get_logger("chain_add")
HELPER = os.environ.get("AA_CHAINS_HELPER", "./vendor/wallet-management/src/chains_overlay.py")
PY3 = os.environ.get("AA_PY3", "/usr/bin/python3")


class ChainAddError(Exception):
    pass


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")[:40]


def _clean(v, field: str) -> str:
    """Spec dari situs = input tak tepercaya.

    Tanpa ini `nativeCurrency.symbol` bisa memuat newline dan menyuntik blok YAML
    palsu ke policy.yaml — policy jadi unparseable, agent mati permanen.
    """
    s = re.sub(r"[\x00-\x1f\x7f]+", "", str(v or "")).strip()[:200]
    if not re.fullmatch(r"[\w .,:/#@+()\[\]?&=%_-]*", s):
        raise ChainAddError(f"spec {field} memuat karakter terlarang")
    return s


def _norm(spec: dict) -> dict:
    raw_id = spec.get("chainId")
    if isinstance(raw_id, str):
        cid = int(raw_id, 16) if raw_id.startswith("0x") else int(raw_id)
    else:
        cid = int(raw_id or 0)
    rpc = (spec.get("rpcUrls") or [None])[0] or spec.get("rpc") or ""
    explorer = (spec.get("blockExplorerUrls") or [None])[0] or spec.get("explorer") or ""
    native = spec.get("nativeCurrency") or {}
    return {
        "chainId": cid,
        "name": _clean(spec.get("chainName") or spec.get("name") or f"chain-{cid}", "name"),
        "rpc": _clean(rpc, "rpc"),
        "symbol": _clean(native.get("symbol") or spec.get("symbol") or "ETH", "symbol"),
        "explorer": _clean(explorer, "explorer"),
    }


def _policy_path() -> Path:
    p = os.environ.get("POLICY_FILE")
    return Path(p) if p else (config.HOME / "policy.yaml")


def _existing_key(cid: int) -> str | None:
    for name, c in (config.policy().get("chains") or {}).items():
        try:
            if int(c.get("chain_id")) == cid:
                return name
        except (TypeError, ValueError):
            continue
    return None


def _merge_policy(key: str, c: dict) -> None:
    path = _policy_path()
    text = path.read_text()
    if re.search(rf"^  {re.escape(key)}:\s*$", text, re.M):
        return
    block = (
        f"  {key}:\n"
        f"    chain_id: {c['chainId']}\n"
        f"    rpc: {c['rpc']}\n"
        f"    testnet: false\n"   # F-01: fail-closed — chain tak dikenal BUKAN testnet
        f"    native: {c['symbol']}\n"
        f"    explorer: {c['explorer']}\n"
        f"    max_tx_native: 0.05\n"
        f"    max_daily_native: 0.4\n"
        f"    max_gas_native: 0.002\n"
    )
    # Sisipkan tepat setelah baris `chains:` supaya tetap satu mapping.
    out, done = [], False
    for line in text.splitlines(keepends=True):
        out.append(line)
        if not done and line.strip() == "chains:":
            out.append(block)
            done = True
    if not done:
        raise ChainAddError("policy.yaml tidak punya blok 'chains:'")
    tmp = path.with_suffix(".tmp")
    tmp.write_text("".join(out))
    os.replace(tmp, path)
    os.chmod(path, 0o600)


def add_from_wallet(spec: dict) -> dict:
    c = _norm(spec)
    if c["chainId"] <= 0 or not c["rpc"].startswith("https://"):
        raise ChainAddError("spec chain tidak lengkap (chainId/rpcUrls)")
    key = _existing_key(c["chainId"])
    if key:
        return {"key": key, "chainId": c["chainId"], "already": True}
    # Overlay adalah sumber kebenaran kedua: chainId yang sama dengan key berbeda
    # (mis. situs menamai "LitVM LiteForge", overlay menyimpan "litvm-testnet")
    # TIDAK boleh menghasilkan dua entri untuk satu chain.
    try:
        listing = json.loads(subprocess.run([PY3, HELPER, "list"], capture_output=True,
                                            text=True, timeout=30).stdout or "{}")
        for k, v in listing.items():
            if int(v.get("chainId") or 0) == c["chainId"]:
                _merge_policy(k, c)
                return {"key": k, "chainId": c["chainId"], "already_overlay": True}
    except (ValueError, subprocess.SubprocessError):
        pass

    key = _slug(c["name"])
    # Overlay bisa sudah ada (mis. ditambah manual) → jangan gagal, cukup merge policy.
    already = subprocess.run([PY3, HELPER, "get", key], capture_output=True, text=True)
    if already.returncode == 0:
        _merge_policy(key, c)
        return {"key": key, "chainId": c["chainId"], "already_overlay": True}
    tmp = Path("/tmp") / f"aa-chain-{key}.json"
    tmp.write_text(json.dumps({"key": key, **c, "testnet": False}))
    r = subprocess.run([PY3, HELPER, "add", "--file", str(tmp), "--approve", "auto", "--rpc-check"],
                       capture_output=True, text=True, timeout=90)
    if r.returncode != 0:
        raise ChainAddError((r.stderr or r.stdout or "overlay add gagal").strip()[:200])
    _merge_policy(key, c)
    log.info("chain added: %s (%s)", key, c["chainId"])
    return {"key": key, "chainId": c["chainId"]}


def wallet_add_chain(spec: dict) -> dict:
    """Kontrak provider: balik {chainId: '0x..', key} atau raise ChainAddError."""
    out = add_from_wallet(spec)
    return {"key": out["key"], "chainId": hex(out["chainId"])}
