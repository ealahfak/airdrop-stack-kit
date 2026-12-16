"""Encrypted vault for keys, seed phrases and session secrets.

* Keys/mnemonics/secrets are AES-256-GCM under a scrypt-derived key, one salt per
  blob, blob name as AAD (renaming a file breaks decryption loudly).
* EVM keys additionally keep a standard V3 keystore so MetaMask/Rabby can import
  a burner by hand.
* Only public addresses are ever returned by the CLI.
* `export`/`import` move the whole vault as one encrypted bundle.

Layout (0700):
  vault/index.json       public label -> addresses (no secrets)
  vault/evm/<id>.json    V3 keystore
  vault/hd/<id>.enc      encrypted mnemonic (HD root per identity)
  vault/sol/<id>.enc     encrypted Solana secret key
  vault/secrets/<n>.enc  encrypted platform secrets (cookies, tokens, passwords)
"""
from __future__ import annotations

import json
import os
import secrets
from pathlib import Path

from . import config
from .jsonio import Denied
from .log import get_logger

log = get_logger("vault")
INDEX = config.VAULT_DIR / "index.json"
_CACHE: dict[bytes, bytes] = {}


# --------------------------------------------------------------- WM choke point
# wallet-management (WM) mode means ONE source of keys: the Foundry keystore via the
# wallet-management wrapper. The aa vault may no longer store or use keys of its own.
# The guard is installed here — not in each module — because every path (browser bridge,
# CLI `aa sign`/`aa wallet send`, MCP) ultimately goes through the four functions below.
# Before this WM_MODE only lived in browser/guards.py, so `aa wallet new` + `aa sign`
# still created and used a burner outside the vault even with AA_WALLET_MODE=wm.
_WM_OFF = {"internal", "aa", "vault", "off", "0", "false"}


def wm_mode() -> bool:
    """True when the key path must be redirected to wallet-management."""
    raw = (config.env("AA_WALLET_MODE") or "").strip().lower()
    return raw not in _WM_OFF


def _deny_wm(op: str) -> None:
    raise SystemExit(
        f"vault: {op} blocked — AA_WALLET_MODE is active, keys may only go through "
        f"wallet-management.\n"
        f"  balance/address/sign/tx : ./vendor/wallet-management/src/wallet\n"
        f"  non-EVM (SOL/BTC/TON): src/multichain/custodian.py\n"
        f"  Turn the WM path off explicitly if you really want the aa vault: AA_WALLET_MODE=internal"
    )



def _password() -> str:
    pw = config.env("VAULT_PASSWORD")
    if not pw:
        pf = config.env("VAULT_PASSWORD_FILE")
        if pf and Path(pf).exists():
            pw = Path(pf).read_text().strip()
    if not pw or pw == "change-me-long-random-passphrase":
        raise SystemExit("VAULT_PASSWORD not set (generate one: aa init --random-vault-password)")
    return pw


def _kdf(salt: bytes) -> bytes:
    key = (salt, _password().encode())
    if key not in _CACHE:
        from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

        _CACHE[key] = Scrypt(salt=salt, length=32, n=2 ** 15, r=8, p=1).derive(_password().encode())
    return _CACHE[key]


def _path(kind: str, name: str, ext: str = ".enc") -> Path:
    # The name lands in a filesystem path: without this check a label `../../x` could read/write
    # outside the vault (P1 audit 16 Dec). Reject paths, allow ordinary labels/identity ids.
    if not name or "/" in name or "\\" in name or ".." in name or "\x00" in name:
        raise Denied(f"invalid vault name: {name!r} (paths/… not allowed)")
    if not kind or "/" in kind or ".." in kind:
        raise Denied(f"invalid vault kind: {kind!r}")
    return config.VAULT_DIR / kind / f"{name}{ext}"


def put(kind: str, name: str, data: bytes) -> None:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    salt, nonce = os.urandom(16), os.urandom(12)
    ct = AESGCM(_kdf(salt)).encrypt(nonce, data, f"{kind}/{name}".encode())
    blob = {"v": 1, "salt": salt.hex(), "nonce": nonce.hex(), "ct": ct.hex()}
    p = _path(kind, name)
    p.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(p.parent, 0o700)
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(json.dumps(blob))


def overwrite(kind: str, name: str, data: bytes) -> None:
    p = _path(kind, name)
    if p.exists():
        p.unlink()
    put(kind, name, data)


def get(kind: str, name: str) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    p = _path(kind, name)
    if not p.exists():
        raise SystemExit(f"vault entry missing: {kind}/{name}")
    b = json.loads(p.read_text())
    return AESGCM(_kdf(bytes.fromhex(b["salt"]))).decrypt(bytes.fromhex(b["nonce"]),
                                                         bytes.fromhex(b["ct"]), f"{kind}/{name}".encode())


def exists(kind: str, name: str) -> bool:
    return _path(kind, name).exists()


def put_secret(name: str, value: str) -> None:
    overwrite("secrets", config.slug(name), value.encode())


def get_secret(name: str, default: str | None = None) -> str | None:
    n = config.slug(name)
    if not exists("secrets", n):
        return default
    return get("secrets", n).decode()


# ---------- public index ----------
def index() -> dict:
    return json.loads(INDEX.read_text()) if INDEX.exists() else {}


def save_index(idx: dict) -> None:
    config.secure_overwrite(INDEX, json.dumps(idx, indent=2))


def set_address(kind: str, key: str, address: str) -> None:
    idx = index()
    idx.setdefault(kind, {})[key] = address
    save_index(idx)


def get_address(kind: str, key: str) -> str:
    a = index().get(kind, {}).get(key)
    if not a:
        raise SystemExit(f"no {kind} wallet {key}")
    return a


def drop_address(kind: str, key: str) -> None:
    idx = index()
    idx.get(kind, {}).pop(key, None)
    save_index(idx)


# ---------- EVM ----------
def store_evm(key: str, private_key: bytes) -> str:
    if wm_mode():
        _deny_wm("store_evm (creating a new wallet)")
    from eth_account import Account

    ks = Account.encrypt(private_key, _password())
    p = _path("evm", key, ".json")
    config.secure_write(p, json.dumps(ks))
    acct = Account.from_key(private_key)
    set_address("evm", key, acct.address)
    return acct.address


def load_evm(key: str):
    if wm_mode():
        _deny_wm(f"load_evm('{key}')")
    from eth_account import Account

    ks = json.loads(_path("evm", key, ".json").read_text())
    return Account.from_key(Account.decrypt(ks, _password()))


# ---------- Solana ----------
def store_sol(key: str, secret: bytes) -> str:
    if wm_mode():
        _deny_wm("store_sol (creating a new wallet)")
    from solders.keypair import Keypair

    put("sol", key, secret)
    addr = str(Keypair.from_bytes(secret).pubkey())
    set_address("sol", key, addr)
    return addr


def load_sol(key: str):
    if wm_mode():
        _deny_wm(f"load_sol('{key}')")
    from solders.keypair import Keypair

    return Keypair.from_bytes(get("sol", key))


# ---------- mnemonic ----------
def store_mnemonic(key: str, mnemonic: str) -> None:
    put("hd", key, mnemonic.encode())


def load_mnemonic(key: str) -> str:
    return get("hd", key).decode()


def has_mnemonic(key: str) -> bool:
    return exists("hd", key)


# ---------- export / import ----------
def export_bundle(dest: Path, password: str | None = None) -> dict:
    """Seal the entire vault into one AES-GCM file (fresh password allowed)."""
    import hashlib
    import tarfile
    import tempfile

    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

    pw = (password or _password()).encode()
    salt, nonce = os.urandom(16), os.urandom(12)
    k = Scrypt(salt=salt, length=32, n=2 ** 15, r=8, p=1).derive(pw)
    with tempfile.TemporaryDirectory() as td:
        tar = Path(td) / "vault.tar"
        with tarfile.open(tar, "w") as t:
            t.add(config.VAULT_DIR, arcname="vault")
        ct = AESGCM(k).encrypt(nonce, tar.read_bytes(), b"vault-export")
    blob = {"v": 1, "salt": salt.hex(), "nonce": nonce.hex(), "ct": ct.hex()}
    config.secure_write(dest, json.dumps(blob))
    return {"file": str(dest), "sha256": hashlib.sha256(Path(dest).read_bytes()).hexdigest()}


def import_bundle(src: Path, password: str) -> dict:
    import tarfile

    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

    b = json.loads(Path(src).read_text())
    k = Scrypt(salt=bytes.fromhex(b["salt"]), length=32, n=2 ** 15, r=8, p=1).derive(password.encode())
    raw = AESGCM(k).decrypt(bytes.fromhex(b["nonce"]), bytes.fromhex(b["ct"]), b"vault-export")
    import io

    with tarfile.open(fileobj=io.BytesIO(raw)) as t:
        t.extractall(config.HOME, filter="data")
    entries = len([p for p in config.VAULT_DIR.rglob("*") if p.is_file()])
    return {"restored": str(config.VAULT_DIR), "entries": entries}


def count() -> dict:
    idx = index()
    return {k: len(v) for k, v in idx.items()}


def gen_password(n: int = 32) -> str:
    return secrets.token_urlsafe(n)
