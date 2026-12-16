"""EVM transaction pipeline: decode -> policy -> simulate -> gate -> sign -> broadcast -> proof.

There is no other broadcast path in the codebase. Anything that moves value (CLI,
quest runner, browser wallet provider, testnet campaigns) funnels through `send()`.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from eth_abi import decode as abi_decode
from eth_utils import to_checksum_address

from .. import budget, chains, config, db, gates, guard, policy, vault
from ..jsonio import Denied
from ..log import get_logger

log = get_logger("send")

SEL = {
    "0xa9059cbb": ("transfer", ["address", "uint256"]),
    "0x095ea7b3": ("approve", ["address", "uint256"]),
    "0x39509351": ("increaseAllowance", ["address", "uint256"]),
    "0x23b872dd": ("transferFrom", ["address", "address", "uint256"]),
    "0xa22cb465": ("setApprovalForAll", ["address", "bool"]),
    "0x42842e0e": ("safeTransferFrom", ["address", "address", "uint256"]),
    "0x87517c45": ("permit2Approve", ["address", "address", "uint160", "uint48"]),
    "0x2e7ba6ef": ("claim", ["uint256", "uint256", "bytes32[]", "uint256"]),
    "0x379607f5": ("claim", ["uint256"]),
}
ZERO = "0x0000000000000000000000000000000000000000"

# Kinds that move/authorise an ERC20 token — all of them hit the token cap.
TOKEN_KINDS = ("approve", "increaseAllowance", "transfer", "transferFrom", "permit2Approve")


def decode(calldata: str) -> dict:
    if not calldata or calldata in ("0x", "0x0"):
        return {"kind": "native"}
    sel = calldata[:10]
    if sel not in SEL:
        return {"kind": "call", "selector": sel}
    name, types = SEL[sel]
    try:
        vals = abi_decode(types, bytes.fromhex(calldata[10:]))
    except Exception:  # noqa: BLE001
        return {"kind": name, "selector": sel, "undecodable": True}
    d = {"kind": name, "selector": sel}
    if name in ("approve", "increaseAllowance", "transfer", "permit2Approve"):
        d["target"] = vals[0]
        d["amount"] = str(int(vals[-1]) if name != "permit2Approve" else int(vals[-2]))
    if name == "transferFrom":
        d["from"], d["target"], d["amount"] = vals[0], vals[1], str(int(vals[2]))
    if name == "setApprovalForAll":
        d["operator"], d["approved"] = vals[0], bool(vals[1])
    if name == "safeTransferFrom":
        d["from"], d["target"], d["token_id"] = vals[0], vals[1], str(vals[2])
    return d


def _human(dec: dict, value_wei: int, chain: str) -> str:
    d = 10 ** policy.decimals(chain)
    if dec["kind"] == "native":
        return f"native transfer {value_wei/d:.6f} on {chain}"
    if dec["kind"] == "call" and not value_wei:
        return "contract call"
    if dec["kind"] in ("approve", "increaseAllowance", "permit2Approve"):
        amt = dec.get("amount", "0")
        tag = "UNLIMITED" if policy.unlimited_approval(amt) else f"{int(amt)/d:.4f}"
        return f"{dec['kind']} {tag} to spender {dec.get('target')}"
    if dec["kind"] == "setApprovalForAll":
        return f"setApprovalForAll operator {dec.get('operator')} -> {dec.get('approved')}"
    return f"contract call {dec.get('selector')} (value {value_wei/d:.6f})"


def _precheck(chain: str, identity_id: str, label: str, to: str | None, dec: dict) -> None:
    """Funds checks that need no network: unlimited approval, NFT operator, token cap.

    Called before `chains.w3()`, so a rejection never waits on RPC and a transaction
    is never sent for something that should have been refused.
    """
    if dec["kind"] in ("approve", "increaseAllowance", "permit2Approve") and policy.unlimited_approval(dec.get("amount")):
        if config.env("AA_ALLOW_UNLIMITED_APPROVAL") != "1":
            raise Denied(
                "unlimited approval (max uint256) refused. Use an explicit amount; "
                "if you really need it, set AA_ALLOW_UNLIMITED_APPROVAL=1 in .env (operator, over SSH).")
        db.event("approval", f"UNLIMITED {dec['kind']} to {dec.get('target')}", identity_id, level="warn")
    if dec["kind"] == "setApprovalForAll" and dec.get("approved"):
        if config.env("AA_ALLOW_OPERATOR_APPROVAL") != "1":
            raise Denied(
                "setApprovalForAll (operator for ALL tokens in the collection) refused. "
                "Set AA_ALLOW_OPERATOR_APPROVAL=1 in .env after operator ACC — the gate is still required.")
        gates.require("approval", f"setApprovalForAll operator {dec.get('operator')} for {label} on {chain}",
                      {"chain": chain, "identity": identity_id, "label": label, "to": to,
                       "operator": dec.get("operator")})
    if dec["kind"] in TOKEN_KINDS and dec.get("amount") and to:
        amount = int(dec["amount"])
        # Hard ceiling first: a template budget may not exceed the chain cap.
        policy.check_token_amount(chain, to, amount, label)
        st = budget.active()
        if st:
            # decimals was already read by check_token_amount above (cached per process).
            tag = policy.token_decimals(chain, to)
            v, why = budget.verdict(to, amount, tag)
            if v == "deny":
                raise Denied(f"budget template {st['id']}: {why}")
            if v == "gate":
                payload = {"chain": chain, "identity": identity_id, "label": label, "to": to,
                           "amount": str(amount), "template": st["id"]}
                gates.require("budget", f"Budget template {st['id']}: {why}\n"
                                        f"{dec['kind']} {amount / 10 ** tag:g} → {to}", payload)
                budget.learn(to, amount, tag)  # only reached here once the gate is ACC'd


def _record_token_spend(chain: str, label: str, to: str | None, dec: dict) -> None:
    if dec["kind"] in TOKEN_KINDS and dec.get("amount") and to:
        db.add_spend(chain, policy.token_key(label, to), int(dec["amount"]))


def send(chain: str, identity_id: str, label: str, to: str | None, *, value_wei: int = 0, calldata: str = "0x",
         broadcast: bool = False, task: str = "", via: str = "cli", contract_creation: bool = False) -> dict:
    guard.check_kill()
    dec = decode(calldata)
    _precheck(chain, identity_id, label, to, dec)
    w3, cfg = chains.w3(chain)
    if to:
        to = to_checksum_address(to)
        if policy.blocked(to):
            raise Denied(f"address is blocklisted: {to}")
    elif not contract_creation:
        raise Denied("send needs a recipient")
    # WM mode: keys live in the Foundry keystore and are never opened by aa.
    # Two paths in the bridge: native without calldata -> `wallet send` (cast send),
    # with calldata -> `wallet sign-tx` (the wrapper's full guard) then the bridge
    # broadcasts. Contract creation (to=None) is calldata too, so it goes down the
    # same path. Do not reject calldata any more: that was an obsolete limit.
    if vault.wm_mode():
        from ..browser import wm_bridge
        wm_addr = wm_bridge.wm_address()
        if not to and not contract_creation:
            raise Denied("WM mode: send needs a recipient")
        # The blocklist and daily cap stay with aa: the wrapper only enforces the
        # per-tx cap (2 testnet / 0 mainnet) + the mainnet lock, and has no daily
        # budget. Without this check the aa daily cap never applied in WM mode.
        if to and policy.blocked(to):
            raise Denied(f"address is blocklisted: {to}")
        policy.check_value(chain, wm_addr, value_wei)
        is_create = not to and bool(calldata and calldata != "0x")
        if not broadcast:
            what = f"deploy ({len(calldata)//2} bytes)" if is_create else f"native transfer {value_wei/1e18:g}"
            return {"simulated": True, "summary": f"WM {what} to {to or 'CREATE'}",
                    "to": to, "value": str(value_wei), "from": wm_addr,
                    "source": "wallet-management",
                    "note": "WM mode: the full guard lives in the wrapper (allowlist, cap, mainnet lock)"}
        # calldata MUST be forwarded: without it the bridge picks the `wallet send`
        # (native) path and the deploy bytecode silently vanishes.
        out = wm_bridge.send(chain, to, value_wei, calldata or "0x")
        # Record the spend so the aa daily cap counts WM-mode transactions too.
        db.add_spend(chain, wm_addr, value_wei)
        _record_token_spend(chain, label, to, dec)
        proof = {"tx": out["tx"], "chain": chain, "from": wm_addr, "to": to or "CREATE",
                 "value": str(value_wei), "via": via, "ts": db.now(),
                 "explorer": chains.explorer(chain, out["tx"]),
                 "source": "wallet-management"}
        p = config.PROOF_DIR / f"tx_{chain}_{out['tx'][2:10]}.json"
        p.write_text(json.dumps(proof, indent=2))
        db.event("tx", out["tx"], identity_id, data={"chain": chain, "label": label, "wm": True})
        return {"tx": out["tx"], "confirmed": True, "explorer": proof["explorer"],
                "summary": proof.get("summary", ""), "proof": str(p),
                "source": "wallet-management"}

    acct = vault.load_evm(label)
    owner = acct.address
    summary = _human(dec, value_wei, chain)
    contract_ok = policy.allowlisted_contract(chain, to or "") or dec["kind"] == "native" or contract_creation

    # simulate before spending a gate/code
    gas = 0
    sim_tx = {"from": owner, "value": value_wei, "data": calldata if calldata != "0x" else b""}
    if to:
        sim_tx["to"] = to
    try:
        gas = int(w3.eth.estimate_gas(sim_tx))
    except Exception as e:  # noqa: BLE001 — revert / no code
        raise Denied(f"simulation reverted: {str(e)[:200]}")
    base = w3.eth.get_block("latest").get("baseFeePerGas") or w3.eth.gas_price
    try:
        prio = w3.eth.max_priority_fee
    except Exception:  # noqa: BLE001
        prio = w3.to_wei(1, "gwei")
    max_fee = min(int(base * 2 + prio), int(base + w3.to_wei(5, "gwei")))
    policy.check_value(chain, label, value_wei, max_fee, gas)

    payload = {"_kind": "tx", "chain": chain, "identity": identity_id, "label": label, "to": to,
               "value": str(value_wei), "data": calldata, "task": task}
    want_gate, reasons = policy.needs_gate("tx", mainnet=not cfg["testnet"], contract_ok=contract_ok)
    if want_gate:
        body = (f"TX {summary}\nfrom {label} {owner}\nto {to}\ngas~{gas} fee~{gas*max_fee/1e18:.8f}\n"
                f"alasan: {'; '.join(reasons)}")
        if not gates.consume(payload):
            gates.require("tx", body, payload)
    elif not gates.consume(payload):
        db.event("tx", f"auto: {summary}", identity_id)

    tx = {"chainId": int(cfg["chain_id"]), "from": owner, "value": value_wei,
          "data": calldata if calldata != "0x" else b"", "nonce": w3.eth.get_transaction_count(owner),
          "gas": gas, "maxFeePerGas": max_fee, "maxPriorityFeePerGas": int(prio), "type": 2}
    if to:
        tx["to"] = to
    signed = acct.sign_transaction(tx)
    raw = signed.raw_transaction if hasattr(signed, "raw_transaction") else signed.rawTransaction
    if not broadcast:
        return {"simulated": True, "summary": summary, "to": to, "value": str(value_wei), "gas": gas,
                "fee_native": gas * max_fee / 1e18, "raw_len": len(raw), "reasons": reasons,
                "explorer": chains.explorer(chain, "pending")}

    h = w3.eth.send_raw_transaction(raw)
    txhash = h.hex() if isinstance(h, str) else h.hex()
    if not txhash.startswith("0x"):
        txhash = "0x" + txhash
    receipt = w3.eth.wait_for_transaction_receipt(h, timeout=180)
    ok = int(receipt.get("status", 0)) == 1
    db.add_spend(chain, label, value_wei + gas * (receipt.get("effectiveGasPrice") or max_fee))
    _record_token_spend(chain, label, to, dec)
    proof = {"tx": txhash, "chain": chain, "from": owner, "to": to, "value": str(value_wei),
             "summary": summary, "gas_used": receipt.get("gasUsed"), "status": ok,
             "block": receipt.get("blockNumber"), "via": via, "ts": db.now(),
             "explorer": chains.explorer(chain, txhash)}
    p = config.PROOF_DIR / f"tx_{chain}_{txhash[2:10]}.json"
    p.write_text(json.dumps(proof, indent=2))
    db.event("tx", txhash, identity_id, data={"chain": chain, "label": label, "ok": ok})
    if not ok:
        raise Denied(f"tx mined but reverted: {txhash}")
    return {"tx": txhash, "confirmed": True, "block": receipt.get("blockNumber"), "gas_used": receipt.get("gasUsed"),
            "explorer": chains.explorer(chain, txhash), "summary": summary, "proof": str(p)}


def approve(chain: str, identity_id: str, label: str, token: str, spender: str,
            amount: int | None = None, broadcast: bool = False) -> dict:
    """ERC20 approve builder. amount None = max uint256 → REFUSED unless AA_ALLOW_UNLIMITED_APPROVAL=1."""
    if amount is None:
        amount = 2 ** 256 - 1
    from eth_abi import encode as abi_encode

    data = "0x095ea7b3" + abi_encode(["address", "uint256"], [to_checksum_address(spender), amount]).hex()
    return send(chain, identity_id, label, token, calldata=data, broadcast=broadcast, via="approve")


def transfer_token(chain: str, identity_id: str, label: str, token: str, to: str, amount: int,
                   broadcast: bool = False) -> dict:
    from eth_abi import encode as abi_encode

    data = "0xa9059cbb" + abi_encode(["address", "uint256"], [to_checksum_address(to), amount]).hex()
    return send(chain, identity_id, label, token, calldata=data, broadcast=broadcast, via="transfer_token")


def wait_balance(address: str, chain: str, min_wei: int, timeout: int = 600) -> dict:
    w3, _ = chains.w3(chain)
    end = time.time() + timeout
    while time.time() < end:
        b = w3.eth.get_balance(to_checksum_address(address))
        if b >= min_wei:
            return {"address": address, "wei": b, "funded": True}
        time.sleep(15)
    return {"address": address, "wei": 0, "funded": False}


def proof_dir() -> Path:
    return config.PROOF_DIR
