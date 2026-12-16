#!/usr/bin/env python3
"""wm_bridge.py — EVM + Solana path from airdrop-agent to wallet-management (WM-1, 26 Nov).

Not a second vault: keys STAY in one place (the Foundry keystore via the wm wrapper for
EVM; the custodian multichain vault for Solana). The aa bridge (guards.WalletBridge)
is patched to call the functions here for personal_sign / typed-data / send, and
for Solana: address + signMessage. Zero private keys are read/written in aa.

Label mapping: aa label 'exec' → wallet-management label from env AA_WM_LABEL
(default 'Executor1'). For Solana: AA_WM_SOL_LABEL (default '<label>-sol' →
'executor1-sol'). aa chain → wm chain is validated against the wrapper allowlist.

Return contract personal/typed: {"address", "signature"}.
Return contract send: {"tx": "0x…"} (broadcast hash) — cast send --json.
Return contract sol_sign: {"address", "signature"} — base58 signature (Phantom format).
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

# --- Solana lane: the multichain custodian vault (not the Foundry keystore) ---
SOL_DIR = "./vendor/wallet-management/src/multichain"
SOL_SIGN = os.path.join(SOL_DIR, "siws_sign.py")
SOL_SIGN_TX = os.path.join(SOL_DIR, "sol_sign_tx.py")
# siws_sign needs pynacl; the host venv has it, the aa venv does not. Can be overridden by env.
SOL_PYTHON = os.environ.get(
    "AA_WM_SOL_PYTHON",
    "python3",
)
# sol_sign_tx needs solders; the aa venv has it, the host venv does not.
SOL_TX_PYTHON = os.environ.get(
    "AA_WM_SOL_TX_PYTHON",
    "python3",
)


def sol_label() -> str:
    """Solana vault label. Default: derived from the EVM label → 'executor1-sol'."""
    env = os.environ.get("AA_WM_SOL_LABEL")
    if env:
        return env
    return f"{WM_LABEL.lower()}-sol"


class WmError(Exception):
    pass


def _missing_hint(path: str, what: str) -> str:
    """Actionable message when a wrapper component is missing.

    This kit does not bundle wallet-management, so the default WM mode ('aa')
    is left without the wrapper. This used to surface as a FileNotFoundError
    traceback; it is now one line that names the way out.
    """
    return (f"{what} is missing: {path}\n"
            "  → this kit ships without wallet-management. Pick one:\n"
            "    1) use the aa internal vault: AA_WALLET_MODE=internal in data/aa-home/.env\n"
            "       (setup.sh writes this automatically when vendor/ is empty)\n"
            "    2) put wallet-management at ./vendor/wallet-management")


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
        raise WmError(f"wm address returned something odd: {out[:60]}")
    return out


def personal_sign(message: str, label: str = WM_LABEL) -> dict:
    sig = _run(["sign", label, message], timeout=60)
    if not sig.startswith("0x") or len(sig) < 130:
        raise WmError(f"wm sign returned something odd: {sig[:60]}")
    return {"address": wm_address(label), "signature": sig}


def typed_sign(typed_json: dict | str, chain: str = "sepolia", label: str = WM_LABEL) -> dict:
    payload = typed_json if isinstance(typed_json, str) else json.dumps(typed_json)
    sig = _run(["sign-typed", label, chain], stdin=payload, timeout=60)
    if not sig.startswith("0x"):
        raise WmError(f"wm sign-typed returned something odd: {sig[:60]}")
    return {"address": wm_address(label), "signature": sig}


def send(chain: str, to: str | None, value_wei: int, calldata: str = "0x",
         label: str = WM_LABEL) -> dict:
    """Broadcast via the wrapper (every wm guard runs: allowlist, cap, mainnet lock, serial lock).

    Native transfer → `wallet send` (cast send). With calldata OR
    contract creation (to=None) the path differs: `wallet sign-tx` signs the
    JSON {to,value,data} with ALL the wrapper's guards (chain allowlist, per-tx cap,
    chainId, mainnet lock), then the bridge broadcasts. Neither path ever
    opens a key.
    """
    wchain = WM_CHAINS.get(chain)
    if not wchain:
        raise WmError(f"chain {chain} is not in the WM_CHAINS map (testnets only)")
    if calldata and calldata != "0x":
        return _send_contract(wchain, to, value_wei, calldata, label)
    eth = value_wei / 10**18
    out = _run(["send", label, wchain, to, f"{eth:.10g}"], timeout=300)
    # the wrapper returns "OK tx: <hash>" — parse from there, never guess the format
    txhash = ""
    for line in (out or "").splitlines():
        line = line.strip()
        if line.startswith("OK tx: 0x"):
            txhash = line.split()[2]
    if not txhash or len(txhash) != 66:
        raise WmError(f"wm send: tx hash not found in output: {out[:200]}")
    return {"tx": txhash}


def _send_contract(wchain: str, to: str | None, value_wei: int, calldata: str,
                   label: str) -> dict:
    """Contract tx: sign via the wrapper (full guard), broadcast via the chain RPC.

    sign_tx.py demands a complete tx (gas, nonce, chainId, fee) — the bridge fills
    it in from the RPC, because a dApp only sends {to, value, data}. Gas is
    estimated with a margin, the fee comes from the live base fee.
    """
    if not calldata.startswith("0x"):
        raise WmError(f"calldata must be hex 0x…, got: {calldata[:20]}")
    from .. import chains as _chains
    w3, _ = _chains.w3(wchain)
    sender = wm_address(label)
    try:
        call = {"from": sender, "value": value_wei, "data": calldata}
        if to:                      # to=None means contract creation
            call["to"] = to
        est = w3.eth.estimate_gas(call)
        gas = int(est * 1.25) + 10000          # margin: state can change between blocks
    except Exception as e:  # noqa: BLE001
        raise WmError(f"estimate_gas failed (the tx would probably revert): {type(e).__name__}: "
                      f"{str(e)[:120]}") from e
    # The `to` field is ALWAYS sent: sign_tx.py requires the field to exist, and
    # `null` is how JSON expresses contract creation. Dropping the key makes the
    # signer reject with "tx missing field: to".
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
        raise WmError(f"sign-tx did not return a raw tx: {signed[:80]}")
    raw_hash = w3.eth.send_raw_transaction(bytes.fromhex(signed[2:])).hex()
    # HexBytes.hex() returns "0x…" on web3 v7 but no prefix on v6.
    # Normalise once here; never check-then-prepend (that yields 0x0x…).
    txhash = raw_hash if raw_hash.startswith("0x") else "0x" + raw_hash
    return {"tx": txhash}


# ---------------------------------------------------------------- Solana lane
def _sol_run(args: list, stdin: bytes | None = None, timeout: int = 60) -> str:
    """Run siws_sign.py with the python that has pynacl (not the aa python)."""
    if not os.path.exists(SOL_PYTHON):
        raise WmError(f"Solana python is missing: {SOL_PYTHON} (set AA_WM_SOL_PYTHON)")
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
    """Public Solana address from the custodian vault (not the aa burner)."""
    out = _sol_run(["address", label or sol_label()])
    # Solana base58: 32-44 chars, never '0x'
    if not out or out.startswith("0x") or not (32 <= len(out) <= 44):
        raise WmError(f"siws address returned something odd: {out[:60]}")
    return out


def sol_sign(message: bytes | str, label: str | None = None) -> dict:
    """Sign a Solana message (signMessage). Returns a base58 signature.

    The signature is returned as a base58 string — the format Phantom/
    Solflare use in window.solana.signMessage. The caller (guards) turns it into a
    byte list for the JSON-RPC response.
    """
    raw = message.encode() if isinstance(message, str) else bytes(message)
    out = _sol_run(["sign", label or sol_label(), "--message-stdin"], stdin=raw)
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        raise WmError(f"siws sign did not return JSON: {out[:120]}")
    sig = data.get("signature") or ""
    addr = data.get("address") or ""
    if not sig or not addr:
        raise WmError(f"siws sign: empty field (sig={bool(sig)} addr={bool(addr)})")
    return {"address": addr, "signature": sig}


def _sol_tx_run(args: list, stdin: bytes | None = None, timeout: int = 90) -> str:
    """Run sol_sign_tx.py with the python that has solders."""
    if not os.path.exists(SOL_TX_PYTHON):
        raise WmError(f"Solana-tx python is missing: {SOL_TX_PYTHON} (set AA_WM_SOL_TX_PYTHON)")
    if not os.path.exists(SOL_SIGN_TX):
        raise WmError(f"sol_sign_tx.py is missing: {SOL_SIGN_TX}")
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
    """Sign a Solana transaction (legacy or versioned). Returns signed base64.

    A Solana signature = Ed25519 over message.serialize(), not over the whole
    transaction bytes — which is why the message lane (siws) cannot be used here.
    """
    if not tx_bytes:
        raise WmError("sol_sign_transaction: tx_bytes empty")
    out = _sol_tx_run(["sign", label or sol_label(), "--tx-stdin"], stdin=base64.b64encode(tx_bytes))
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        raise WmError(f"sol_sign_tx did not return JSON: {out[:120]}")
    signed = data.get("signed_b64") or ""
    addr = data.get("address") or ""
    if not signed or not addr:
        raise WmError(f"sol_sign_tx: empty field (signed={bool(signed)} addr={bool(addr)})")
    return {"address": addr, "kind": data.get("kind"), "signed_b64": signed}
