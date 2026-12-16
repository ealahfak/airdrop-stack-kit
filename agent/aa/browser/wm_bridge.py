#!/usr/bin/env python3
"""wm_bridge.py — jalur EVM + Solana airdrop-agent → wallet-management (WM-1, 26 Nov).

Bukan vault kedua: kunci TETAP satu tempat (keystore Foundry via wrapper wm untuk
EVM; vault multichain custodian untuk Solana). aa bridge (guards.WalletBridge)
dipatch memanggil fungsi di sini untuk personal_sign / typed-data / send, dan
untuk Solana: alamat + signMessage. Nol private key dibaca/ditulis di aa.

Mapping label: label aa 'exec' → label wallet-management dari env AA_WM_LABEL
(default 'Executor1'). Untuk Solana: AA_WM_SOL_LABEL (default '<label>-sol' →
'executor1-sol'). Chain aa → chain wm divalidasi ke allowlist wrapper.

Kontrak return personal/typed: {"address", "signature"}.
Kontrak send: {"tx": "0x…"} (hash broadcast) — cast send --json.
Kontrak sol_sign: {"address", "signature"} — signature base58 (format Phantom).
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
from pathlib import Path

WM = "./vendor/wallet-management/src/wallet"
WM_LABEL = os.environ.get("AA_WM_LABEL", "Executor1")
WM_CHAINS = {  # chain aa → chain wm (allowlist wrapper)
    "sepolia": "sepolia", "base-sepolia": "base-sepolia", "arbitrum-sepolia": "arbitrum-sepolia",
    "optimism-sepolia": "optimism-sepolia", "giwa-sepolia": "giwa-sepolia",
    "litvm-testnet": "litvm-testnet",
}

# --- lane Solana: vault multichain custodian (bukan keystore Foundry) ---
SOL_DIR = "./vendor/wallet-management/src/multichain"
SOL_SIGN = os.path.join(SOL_DIR, "siws_sign.py")
SOL_SIGN_TX = os.path.join(SOL_DIR, "sol_sign_tx.py")
# siws_sign butuh pynacl; venv host punya, venv aa tidak. Bisa ditimpa env.
SOL_PYTHON = os.environ.get(
    "AA_WM_SOL_PYTHON",
    "python3",
)
# sol_sign_tx butuh solders; venv aa punya, venv host tidak.
SOL_TX_PYTHON = os.environ.get(
    "AA_WM_SOL_TX_PYTHON",
    "python3",
)


def sol_label() -> str:
    """Label vault Solana. Default: turunan label EVM → 'executor1-sol'."""
    env = os.environ.get("AA_WM_SOL_LABEL")
    if env:
        return env
    return f"{WM_LABEL.lower()}-sol"


class WmError(Exception):
    pass


def _missing_hint(path: str, what: str) -> str:
    """Pesan actionable saat komponen wrapper tidak ada.

    Kit ini tidak mem-bundle wallet-management, jadi mode WM default ('aa')
    kehilangan wrapper. Dulu ini muncul sebagai traceback FileNotFoundError;
    sekarang satu baris yang menyebut jalan keluarnya.
    """
    return (f"{what} tidak ada: {path}\n"
            "  → kit ini tanpa wallet-management. Pilih salah satu:\n"
            "    1) pakai vault internal aa: AA_WALLET_MODE=internal di data/aa-home/.env\n"
            "       (setup.sh menulis ini otomatis kalau vendor/ kosong)\n"
            "    2) taruh wallet-management di ./vendor/wallet-management")


def _run(args: list, stdin: str | None = None, timeout: int = 120) -> str:
    if not os.path.exists(WM):
        raise WmError(_missing_hint(WM, "wallet wrapper"))
    try:
        r = subprocess.run([WM] + args, input=stdin, capture_output=True,
                           text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise WmError(f"wm timeout {timeout}s: {args[0]}")
    if r.returncode != 0:
        raise WmError(f"wm {args[0]} rc={r.returncode}: {(r.stderr or r.stdout)[:200]}")
    return r.stdout.strip()


def wm_address(label: str = WM_LABEL) -> str:
    out = _run(["address", label])
    if not out.startswith("0x") or len(out) != 42:
        raise WmError(f"wm address balik aneh: {out[:60]}")
    return out


def personal_sign(message: str, label: str = WM_LABEL) -> dict:
    sig = _run(["sign", label, message], timeout=60)
    if not sig.startswith("0x") or len(sig) < 130:
        raise WmError(f"wm sign balik aneh: {sig[:60]}")
    return {"address": wm_address(label), "signature": sig}


def typed_sign(typed_json: dict | str, chain: str = "sepolia", label: str = WM_LABEL) -> dict:
    payload = typed_json if isinstance(typed_json, str) else json.dumps(typed_json)
    sig = _run(["sign-typed", label, chain], stdin=payload, timeout=60)
    if not sig.startswith("0x"):
        raise WmError(f"wm sign-typed balik aneh: {sig[:60]}")
    return {"address": wm_address(label), "signature": sig}


def send(chain: str, to: str | None, value_wei: int, calldata: str = "0x",
         label: str = WM_LABEL) -> dict:
    """Broadcast via wrapper (semua guard wm jalan: allowlist, cap, mainnet lock, lock serial).

    Native transfer → `wallet send` (cast send). Kalau ada calldata ATAU
    contract creation (to=None), jalur berbeda: `wallet sign-tx` menandatangani
    JSON {to,value,data} dengan SEMUA guard wrapper (allowlist chain, cap per-tx,
    chainId, mainnet lock), lalu bridge yang broadcast. Dua jalur ini sama-sama
    tidak pernah membuka kunci.
    """
    wchain = WM_CHAINS.get(chain)
    if not wchain:
        raise WmError(f"chain {chain} tak ada di peta WM_CHAINS (testnet saja)")
    if calldata and calldata != "0x":
        return _send_contract(wchain, to, value_wei, calldata, label)
    eth = value_wei / 10**18
    out = _run(["send", label, wchain, to, f"{eth:.10g}"], timeout=300)
    # wrapper balik "OK tx: <hash>" — parse dari situ, jangan tebak format
    txhash = ""
    for line in (out or "").splitlines():
        line = line.strip()
        if line.startswith("OK tx: 0x"):
            txhash = line.split()[2]
    if not txhash or len(txhash) != 66:
        raise WmError(f"wm send: hash tx tidak ketemu di output: {out[:200]}")
    return {"tx": txhash}


def _send_contract(wchain: str, to: str | None, value_wei: int, calldata: str,
                   label: str) -> dict:
    """Tx kontrak: sign lewat wrapper (guard penuh), broadcast lewat RPC chain.

    sign_tx.py menuntut tx lengkap (gas, nonce, chainId, fee) — bridge yang
    melengkapi dari RPC, karena dApp hanya mengirim {to, value, data}. Nilai
    gas di-estimasi dengan margin, fee dari base fee live.
    """
    if not calldata.startswith("0x"):
        raise WmError(f"calldata harus hex 0x…, dapat: {calldata[:20]}")
    from .. import chains as _chains
    w3, _ = _chains.w3(wchain)
    sender = wm_address(label)
    try:
        call = {"from": sender, "value": value_wei, "data": calldata}
        if to:                      # to=None berarti contract creation
            call["to"] = to
        est = w3.eth.estimate_gas(call)
        gas = int(est * 1.25) + 10000          # margin: state bisa berubah antar blok
    except Exception as e:  # noqa: BLE001
        raise WmError(f"estimate_gas gagal (tx mungkin akan revert): {type(e).__name__}: "
                      f"{str(e)[:120]}") from e
    # Field `to` SELALU dikirim: sign_tx.py mewajibkan field itu ada, dan
    # `null` adalah cara JSON menyatakan contract creation. Menghilangkan
    # key-nya bikin signer menolak "tx kekurangan field: to".
    tx = {
        "to": to,                   # None -> null -> CREATE
        "value": str(value_wei), "data": calldata,
        "gas": str(gas),
        "nonce": str(w3.eth.get_transaction_count(sender)),
        "chainId": str(w3.eth.chain_id),
    }
    base = w3.eth.get_block("latest").get("baseFeePerGas")
    if base:
        prio = w3.to_wei(2, "gwei")
        tx["maxPriorityFeePerGas"] = str(prio)
        tx["maxFeePerGas"] = str(int(base * 2) + prio)
    else:
        tx["gasPrice"] = str(w3.eth.gas_price)
    signed = _run(["sign-tx", label, wchain, "-"], stdin=json.dumps(tx),
                  timeout=300).strip()
    if not signed.startswith("0x") or len(signed) < 20:
        raise WmError(f"sign-tx tidak balik raw tx: {signed[:80]}")
    raw_hash = w3.eth.send_raw_transaction(bytes.fromhex(signed[2:])).hex()
    # HexBytes.hex() mengembalikan "0x…" di web3 v7 tapi tanpa prefix di v6.
    # Normalisasi sekali di sini; jangan cek-lalu-tambah (itu bikin 0x0x…).
    txhash = raw_hash if raw_hash.startswith("0x") else "0x" + raw_hash
    return {"tx": txhash}


# ---------------------------------------------------------------- Solana lane
def _sol_run(args: list, stdin: bytes | None = None, timeout: int = 60) -> str:
    """Jalankan siws_sign.py dengan python yang punya pynacl (bukan python aa)."""
    if not os.path.exists(SOL_PYTHON):
        raise WmError(f"python Solana tidak ada: {SOL_PYTHON} (set AA_WM_SOL_PYTHON)")
    if not os.path.exists(SOL_SIGN):
        raise WmError(_missing_hint(SOL_SIGN, "siws_sign.py"))
    try:
        r = subprocess.run([SOL_PYTHON, SOL_SIGN] + args, input=stdin,
                           capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise WmError(f"siws timeout {timeout}s: {args[0]}")
    if r.returncode != 0:
        err = (r.stderr or b"").decode("utf-8", "replace")[:300]
        raise WmError(f"siws {args[0]} rc={r.returncode}: {err}")
    return r.stdout.decode("utf-8", "replace").strip()


def sol_address(label: str | None = None) -> str:
    """Alamat Solana publik dari vault custodian (bukan burner aa)."""
    out = _sol_run(["address", label or sol_label()])
    # base58 Solana: 32-44 char, tidak pernah '0x'
    if not out or out.startswith("0x") or not (32 <= len(out) <= 44):
        raise WmError(f"siws address balik aneh: {out[:60]}")
    return out


def sol_sign(message: bytes | str, label: str | None = None) -> dict:
    """Tanda tangan pesan Solana (signMessage). Return signature base58.

    Signature dikembalikan sebagai base58 string — format yang dipakai Phantom/
    Solflare di window.solana.signMessage. Caller (guards) mengubahnya ke bytes
    list untuk respons JSON-RPC.
    """
    raw = message.encode() if isinstance(message, str) else bytes(message)
    out = _sol_run(["sign", label or sol_label(), "--message-stdin"], stdin=raw)
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        raise WmError(f"siws sign balik bukan JSON: {out[:120]}")
    sig = data.get("signature") or ""
    addr = data.get("address") or ""
    if not sig or not addr:
        raise WmError(f"siws sign: field kosong (sig={bool(sig)} addr={bool(addr)})")
    return {"address": addr, "signature": sig}


def _sol_tx_run(args: list, stdin: bytes | None = None, timeout: int = 90) -> str:
    """Jalankan sol_sign_tx.py dengan python yang punya solders."""
    if not os.path.exists(SOL_TX_PYTHON):
        raise WmError(f"python Solana-tx tidak ada: {SOL_TX_PYTHON} (set AA_WM_SOL_TX_PYTHON)")
    if not os.path.exists(SOL_SIGN_TX):
        raise WmError(f"sol_sign_tx.py tidak ada: {SOL_SIGN_TX}")
    try:
        r = subprocess.run([SOL_TX_PYTHON, SOL_SIGN_TX] + args, input=stdin,
                           capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise WmError(f"sol_sign_tx timeout {timeout}s: {args[0]}")
    if r.returncode != 0:
        err = (r.stderr or b"").decode("utf-8", "replace")[:300]
        raise WmError(f"sol_sign_tx {args[0]} rc={r.returncode}: {err}")
    return r.stdout.decode("utf-8", "replace").strip()


def sol_sign_transaction(tx_bytes: bytes, label: str | None = None) -> dict:
    """Tanda tangan transaksi Solana (legacy atau versioned). Return base64 signed.

    Signature Solana = Ed25519 atas message.serialize(), bukan atas seluruh byte
    transaksi — karena itu lane message (siws) tidak bisa dipakai di sini.
    """
    if not tx_bytes:
        raise WmError("sol_sign_transaction: tx_bytes kosong")
    out = _sol_tx_run(["sign", label or sol_label(), "--tx-stdin"], stdin=base64.b64encode(tx_bytes))
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        raise WmError(f"sol_sign_tx balik bukan JSON: {out[:120]}")
    signed = data.get("signed_b64") or ""
    addr = data.get("address") or ""
    if not signed or not addr:
        raise WmError(f"sol_sign_tx: field kosong (signed={bool(signed)} addr={bool(addr)})")
    return {"address": addr, "kind": data.get("kind"), "signed_b64": signed}
