"""Wallet bridge between the injected page provider and the Python guards.

Every request hits policy first. The page never gets a signature the operator did not
approve (or that the active mode did not authorise within caps).
"""
from __future__ import annotations

import asyncio
import base64
import json
from urllib.parse import urlparse

from .. import chains, db, gates, policy, scam_check, vault
from ..jsonio import Denied, Gate
from ..log import get_logger
from ..wallet import send as sender
from ..wallet import sign as signer
from . import wm_bridge
from . import wallet_perms

log = get_logger("bridge")

# WM-1 bridge: AA_WALLET_MODE=wm → signing/tx goes through the wallet-management wrapper
# (keys stay in the Foundry keystore), NOT the aa vault. The aa connect guard + policy
# still run ON TOP of the wrapper — two layers, not a replacement.
_os = __import__("os")
_WM_ENV = _os.environ.get("AA_WALLET_MODE", "wm").strip().lower()
# Default = wm (Foundry keystore). Turn it off explicitly: AA_WALLET_MODE=internal|aa|vault|off|0|false.
# The single source of truth is vault.wm_mode() so the browser path and the
# CLI path (`aa sign`, `aa wallet send`) can never disagree about the mode.
#
# FAIL-CLOSED. It used to be `vault.wm_mode() and os.path.exists(WM)` — when the
# wallet-management wrapper was missing or moved path, WM_MODE silently became False and
# every path fell back to the aa vault burner with no warning at all. That burner must not
# be used for real work (operator rule: wallets go through wallet-management only),
# so the condition must be LOUD and REFUSING, not a silent downgrade.
_WM_REQ = vault.wm_mode()
WM_MODE = _WM_REQ and _os.path.exists(wm_bridge.WM)
if _WM_REQ and not WM_MODE:
    raise SystemExit(
        "guards: AA_WALLET_MODE asks for the wallet-management path, but the wrapper is missing:\n"
        f"  {wm_bridge.WM}\n"
        "  Refusing to run — fallback to the aa vault burner is DISABLED (operator rule:\n"
        "  wallets go through wallet-management only).\n"
        "  Fix the wrapper path, or turn the WM path off explicitly if you really want the aa vault:\n"
        "  AA_WALLET_MODE=internal"
    )


class WalletBridge:
    def __init__(self, browser):
        self.b = browser
        self.identity_id = browser.identity_id
        self.chain = browser.chain
        self._label = None
        self._events: list[dict] = []

    @property
    def label(self) -> str:
        if self._label:
            return self._label
        if WM_MODE:
            # WM mode: the valid label is the wallet-management label, not a row in the
            # aa `wallets` table (which in WM mode only holds archived burners).
            # Without this branch, quest/deploy fails with "identity has no EVM wallet"
            # even though the WM wallet clearly exists — the same bug was once fixed in
            # testnet/deploy.py but missed here.
            self._label = wm_bridge.WM_LABEL
            return self._label
        ws = db.wallets(self.identity_id, "evm")
        if not ws:
            raise Denied("identity has no EVM wallet")
        self._label = ws[0]["label"]
        return self._label

    @label.setter
    def label(self, v: str) -> None:
        self._label = v

    @property
    def address(self) -> str:
        if WM_MODE:
            return wm_bridge.wm_address()
        return vault.get_address("evm", self.label)

    @property
    def sol_address(self) -> str:
        if WM_MODE:
            try:
                return wm_bridge.sol_address()
            except Exception as e:  # noqa: BLE001
                log.warning("wm solana address failed (%s) — empty fallback", e)
                return ""
        ws = db.wallets(self.identity_id, "sol")
        return ws[0]["address"] if ws else ""

    def _origin(self, source) -> str:
        """`source` comes from Playwright: a mapping whose "frame" is a Frame object."""
        try:
            frame = source.get("frame") if hasattr(source, "get") else getattr(source, "frame", None)
            url = getattr(frame, "url", None) or (frame.get("url") if hasattr(frame, "get") else "")
            parsed = urlparse(url or "")
            # A wallet request only means something on a real page. When the tab is
            # sitting on chrome-error://chromewebdata/ (a failed load) the hostname
            # is "chromewebdata" — asking the operator to approve a wallet connect
            # to that is nonsense, and it parks the quest behind an approval nobody
            # can sensibly grant.
            if parsed.scheme not in ("http", "https"):
                return ""
            return (parsed.hostname or "").lower()
        except Exception:  # noqa: BLE001
            return ""

    def _log(self, **kw) -> None:
        kw["ts"] = db.now()
        self._events = (self._events + [kw])[-40:]

    async def events(self) -> list[dict]:
        return self._events

    # ---------- EVM ----------
    async def evm(self, source: dict, method: str, params_json: str) -> str:
        params = json.loads(params_json or "[]")
        origin = self._origin(source)
        try:
            res = await asyncio.to_thread(self._evm_sync, origin, method, params)
        except Gate as e:
            res = {"error": {"code": 4001, "message": f"approval needed: {e}"}}
        except Denied as e:
            res = {"error": {"code": 4100, "message": str(e)}}
        except Exception as e:  # noqa: BLE001
            log.exception("bridge error %s", method)
            res = {"error": {"code": -32603, "message": f"{type(e).__name__}: {e}"}}
        self._log(method=method, origin=origin, result="ok" if "error" not in res else res["error"]["message"])
        return json.dumps(res, default=str)

    def _guard(self, origin: str) -> dict:
        if not origin:
            raise Denied("no page origin")
        # deep=True so domain age actually counts. Without it the gate judged on
        # TLD alone and a 4-month-old project on .xyz looked the same as a
        # week-old drainer.
        v = scam_check.check_url("https://" + origin, deep=True)
        if v["verdict"] == "bad":
            raise Denied(f"origin {origin} looks like a drainer ({'; '.join(v['reasons'])})")
        return v

    def _needs_connect_gate(self, origin: str, verdict: dict) -> bool:
        if policy.domain_ok(origin) and (verdict["verdict"] == "ok" or policy.origin_trusted(origin)):
            return False
        if verdict["verdict"] == "ok" and policy.mode() == "turbo" and policy.cfg().get("auto_allowlist_domains", True):
            policy.allow_domain(origin)
            db.event("policy", f"auto-allowlisted {origin}", self.identity_id)
            return False
        payload = {"_kind": "connect", "identity_id": self.identity_id, "origin": origin}
        if gates.consume(payload):
            policy.allow_domain(origin)
            policy.origin_trust(origin)  # one ACC per origin, even when the TLD verdict is warn
            return False
        return True

    def _evm_sync(self, origin: str, method: str, params: list) -> dict:
        if method == "eth_accounts":
            # Per-origin permission (wallet_perms): sites that log in client-side (wagmi
            # stores wagmi.store, zero cookies — card #20) call eth_accounts
            # on reload. With no stored permission the answer is [] → the site logs out and
            # "connect is not durable" even though the wallet is the same.
            return {"result": [self.address]} if wallet_perms.has(self.identity_id, origin) else {"result": []}
        if method in ("eth_chainId", "net_version"):
            cid = int(chains.cfg(self.chain)["chain_id"])
            return {"result": hex(cid) if method == "eth_chainId" else str(cid)}
        if method == "wallet_getPermissions":
            return {"result": [{"parentCapability": "eth_accounts"}]} if wallet_perms.has(self.identity_id, origin) else {"result": []}
        if method in ("wallet_requestPermissions", "eth_requestAccounts"):
            v = self._guard(origin)
            if self._needs_connect_gate(origin, v):
                gates.require("connect", f"Connect wallet {self.address} to {origin} "
                                         f"(scam_check={v['verdict']}: {'; '.join(v['reasons']) or 'clean'})",
                              {"_kind": "connect", "identity_id": self.identity_id, "origin": origin})
            # Gate passed (or origin already trusted) = permission stored per origin.
            # This is what keeps a client-side-login site from logging out on reload.
            wallet_perms.grant(self.identity_id, origin, self.address)
            return {"result": [self.address]}
        if method == "wallet_addEthereumChain":
            # F6: the site requests a new chain (e.g. LitVM 4441). Validate + write the
            # wallet-management overlay (RPC check, reject mainnet) then merge it into the
            # runtime policy, so a switch/sign in the same process recognises it right away.
            from . import chain_add
            spec = (params or [{}])[0]
            # F-01 (audit 14 Dec): the origin drainer check is MANDATORY before a chain is
            # registered. This path used to run without _guard → a malicious site could inject
            # chain metadata and mark a mainnet chain as testnet.
            self._guard(origin)
            try:
                out = chain_add.wallet_add_chain(spec)
            except chain_add.ChainAddError as e:
                raise Denied(f"add chain rejected: {e}")
            self.chain = out["key"]
            self.b.chain = out["key"]
            db.event("chain", f"dApp added chain {out['key']} ({out['chainId']})", self.identity_id)
            return {"result": None, "chainId": out["chainId"]}
        if method == "wallet_switchEthereumChain":
            want = int(params[0]["chainId"], 16) if params else 0
            for name in chains.all_chains():
                if int(policy.chain(name)["chain_id"]) == want:
                    self.chain = name
                    self.b.chain = name
                    return {"result": None, "chainId": hex(want)}
            raise Denied(f"chain {want} not in policy.yaml")
        if method == "wallet_watchAsset":
            return {"result": True}
        if method == "personal_sign":
            msg = params[0]
            text = _decode_hex(msg)
            # The WM branch used to skip EVERY guard the burner path has:
            # scam_check, origin allowlist, and the ACC gate. That meant a drainer site
            # that was not allowlisted could request a signature with zero
            # checks — weaker than the burner path. Now they are aligned.
            v = self._guard(origin)
            if self._needs_connect_gate(origin, v):
                gates.require("connect", f"Connect wallet {self.address} to {origin} "
                                         f"(scam_check={v['verdict']}: {'; '.join(v['reasons']) or 'clean'})",
                              {"_kind": "connect", "identity_id": self.identity_id, "origin": origin})
            summary = signer.summarize_message(text)
            gate, _reasons = policy.needs_gate("sign_text", identity_id=self.identity_id)
            if gate:
                gates.require("sign_text",
                              f"Sign message at {origin} ({summary['chars']} chars)\n{text[:280]}",
                              {"_kind": "sign_text", "identity_id": self.identity_id,
                               "label": self.label, "message": text, "origin": origin})
            if WM_MODE:
                out = wm_bridge.personal_sign(text)
            else:
                out = signer.personal(self.identity_id, self.label, text, origin, broadcast_gate=False)
            self._log(kind="sign_text", origin=origin)
            return {"result": out["signature"]}
        if method in ("eth_signTypedData_v4", "eth_signTypedData_v3", "eth_signTypedData"):
            typed = params[1] if len(params) > 1 else params[0]
            # Same as personal_sign: the WM branch used to run without scam_check/allowlist/ACC.
            v = self._guard(origin)
            if self._needs_connect_gate(origin, v):
                gates.require("connect", f"Connect wallet {self.address} to {origin} "
                                         f"(scam_check={v['verdict']}: {'; '.join(v['reasons']) or 'clean'})",
                              {"_kind": "connect", "identity_id": self.identity_id, "origin": origin})
            s = signer.summarize_typed(typed if isinstance(typed, dict) else json.loads(typed))
            mainnet = int(s.get("chain_id") or 1) in (1, 8453, 10, 42161, 137, 56)
            gate, _reasons = policy.needs_gate("sign_typed", risky=s["risky"], mainnet=mainnet)
            if gate:
                detail = (f"Typed data {s['primary']} at {origin} chain={s.get('chain_id')}\n"
                          f"fields: {', '.join(s['fields'][:12])}\n"
                          f"value: {json.dumps(s['value_fields'], ensure_ascii=False)[:300]}")
                gates.require("sign_typed", detail,
                              {"_kind": "sign_typed", "identity_id": self.identity_id,
                               "label": self.label, "typed": typed, "origin": origin})
            if WM_MODE:
                out = wm_bridge.typed_sign(typed, chain=self.chain)
            else:
                out = signer.typed(self.identity_id, self.label, typed, origin)
            self._log(kind="sign_typed", origin=origin)
            return {"result": out["signature"]}
        if method == "eth_sendTransaction":
            tx = params[0]
            to = tx.get("to")
            if not to:
                raise Denied("contract creation from the page is not supported yet")
            value = int(tx.get("value", "0x0"), 16)
            data = tx.get("data") or tx.get("input") or "0x"
            # Audit 16 Dec (P0 #3): this branch used to run WITHOUT scam_check/allowlist/connect
            # and hardcoded contract_ok=True, so a drainer site could request a tx and an
            # unknown contract on testnet passed without ACC. It now matches
            # personal_sign / typed data.
            v = self._guard(origin)
            if self._needs_connect_gate(origin, v):
                gates.require("connect", f"Connect wallet {self.address} to {origin} "
                                         f"(scam_check={v['verdict']}: {'; '.join(v['reasons']) or 'clean'})",
                              {"_kind": "connect", "identity_id": self.identity_id, "origin": origin})
            payload = gates.with_data(
                {"_kind": "tx", "chain": self.chain, "identity": self.identity_id,
                 "label": self.label, "to": to, "value": str(value)}, data or "0x")
            if WM_MODE:
                # The gate is MANDATORY here too: the browser path used to call
                # wm_bridge.send directly, so a mainnet tx from a dApp could pass
                # without operator ACC. Rule: testnet immediate, mainnet gated.
                if not gates.consume(payload):
                    want, reasons = policy.needs_gate(
                        "tx", mainnet=not policy.chain(self.chain).get("testnet"),
                        contract_ok=policy.allowlisted_contract(self.chain, to))
                    if want:
                        gates.require(
                            "tx", f"dApp tx {self.chain} → {to} value {value} from {self.label}"
                                  f" (reason: {'; '.join(reasons)})", payload)
                out = wm_bridge.send(self.chain, to, value, calldata=data)
                self._log(kind="tx", origin=origin)
                return {"result": out["tx"]}
            out = sender.send(self.chain, self.identity_id, self.label, to,
                              value_wei=value, calldata=data, broadcast=True, via="browser")
            self._log(kind="tx", origin=origin)
            return {"result": out["tx"], "proof": out.get("proof")}
        if method == "eth_estimateGas":
            w3, _ = chains.w3(self.chain)
            tx = params[0]
            gas = w3.eth.estimate_gas({"from": tx.get("from", self.address), "to": tx.get("to"),
                                       "value": int(tx.get("value", "0x0"), 16),
                                       "data": tx.get("data", "0x")})
            return {"result": hex(gas)}
        if method in ("eth_gasPrice", "eth_blockNumber", "eth_getBalance", "eth_getTransactionCount",
                      "eth_getTransactionReceipt", "eth_call"):
            w3, _ = chains.w3(self.chain)
            if method == "eth_call":
                p = params[0]
                r = w3.eth.call({"to": p.get("to"), "data": p.get("data", "0x")},
                                p.get("block_identifier", "latest"))
                return {"result": r.hex()}
            if method == "eth_gasPrice":
                return {"result": hex(w3.eth.gas_price)}
            if method == "eth_blockNumber":
                return {"result": hex(w3.eth.block_number)}
            if method == "eth_getBalance":
                return {"result": hex(w3.eth.get_balance(params[0]))}
            if method == "eth_getTransactionCount":
                return {"result": hex(w3.eth.get_transaction_count(params[0]))}
            if method == "eth_getTransactionReceipt":
                r = w3.eth.get_transaction_receipt(params[0])
                return {"result": dict(r) if r else None}
            return {"result": None}
        raise Denied(f"unsupported method {method}")

    # ---------- Solana ----------
    async def solana(self, source: dict, method: str, params_json: str) -> str:
        params = json.loads(params_json or "[]")
        origin = self._origin(source)
        try:
            res = await asyncio.to_thread(self._sol_sync, origin, method, params)
        except Gate as e:
            res = {"error": {"code": 4001, "message": f"approval needed: {e}"}}
        except Denied as e:
            res = {"error": {"code": 4100, "message": str(e)}}
        except Exception as e:  # noqa: BLE001
            log.exception("sol bridge error %s", method)
            res = {"error": {"code": -32603, "message": f"{type(e).__name__}: {e}"}}
        self._log(method=f"sol:{method}", origin=origin)
        return json.dumps(res, default=str)

    def _sol_addr(self) -> str:
        if WM_MODE:
            try:
                return wm_bridge.sol_address()
            except Exception as e:  # noqa: BLE001
                raise Denied(f"wm solana address failed: {type(e).__name__}: {e}")
        ws = db.wallets(self.identity_id, "sol")
        if not ws:
            raise Denied("identity has no Solana wallet")
        return ws[0]["address"]

    def _sol_sync(self, origin: str, method: str, params: list) -> dict:
        from solders.transaction import Transaction

        v = self._guard(origin)
        if method in ("connect", "wallet_requestPermissions", "eth_requestAccounts"):
            if self._needs_connect_gate(origin, v):
                gates.require("connect", f"Connect Solana wallet {self._sol_addr()} to {origin} "
                                         f"(scam_check={v['verdict']})",
                              {"_kind": "connect", "identity_id": self.identity_id, "origin": origin,
                               "chain_family": "sol"})
            return {"result": {"publicKey": self._sol_addr()}}
        if method in ("disconnect",):
            return {"result": None}
        if method == "signMessage":
            raw = params[0]
            data = bytes(raw) if isinstance(raw, list) else base64.b64decode(raw)
            # Same as EVM: the WM branch used to sign an arbitrary message with no
            # gate at all. A SiWS login is safe, but the same message could be a
            # transaction approval/authorisation — so it must go through ACC too.
            gate, _reasons = policy.needs_gate("sign_text", identity_id=self.identity_id)
            if gate:
                preview = data.decode("utf-8", "replace")[:280]
                gates.require("sign_text",
                              f"Sign Solana message at {origin} ({len(data)} bytes)\n{preview}",
                              {"_kind": "sign_text", "identity_id": self.identity_id,
                               "label": self.label, "message": preview, "origin": origin,
                               "chain_family": "sol"})
            if WM_MODE:
                out = wm_bridge.sol_sign(data)
                sig_b58 = out["signature"]
                # Phantom returns the signature as a byte array, not base58.
                sig_bytes = _b58decode(sig_b58)
                return {"result": {"signature": list(sig_bytes), "publicKey": out["address"]}}
            ws = db.wallets(self.identity_id, "sol")
            kp = vault.load_sol(ws[0]["label"])
            sig = kp.sign_message(data)
            return {"result": {"signature": list(bytes(sig)), "publicKey": self._sol_addr()}}
        if method in ("signTransaction", "signAndSendTransaction"):
            cfg = chains.sol("solana-devnet" if "solana-devnet" in chains.all_chains() else
                             [c for c in chains.all_chains() if policy.chain(c).get("kind") == "solana"][0])
            raw = params[0]
            tx_bytes = base64.b64decode(raw) if isinstance(raw, str) else bytes(raw)
            from ..wallet import sol as solw

            # The wallet-adapter sends a legacy OR a versioned transaction (MessageV0).
            # `Transaction.from_bytes` raises ValueError for versioned, so parsing must
            # try both — versioned used to crash this path before it could be signed.
            tx = None
            is_versioned = False
            try:
                tx = Transaction.from_bytes(tx_bytes)
            except Exception:  # noqa: BLE001
                try:
                    from solders.transaction import VersionedTransaction as _Vtx
                    _v = _Vtx.from_bytes(tx_bytes)
                    is_versioned = True
                    tx = _v
                except Exception as e:  # noqa: BLE001
                    raise Denied(f"solana: transaction cannot be parsed (legacy/versioned): {e}")

            # The signer MUST be our wallet. Without this check, a transaction
            # built for another wallet still got signed and paid for by us.
            # Legacy and versioned both put the signer first in account_keys
            # (header.num_required_signatures decides how many).
            try:
                n_sig = int(tx.message.header.num_required_signatures)
                required = [str(k) for k in tx.message.account_keys[:n_sig]]
            except Exception:  # noqa: BLE001
                required = []
            me = self._sol_addr()
            if required and me not in required:
                raise Denied(f"solana: wallet {me} is not a signer of the transaction "
                             f"(signers: {', '.join(required[:3])}) — refusing")

            # Label for policy/spend: in WM mode there is no wallet DB row, so use the
            # vault label. Without this policy.check_value was called with an empty label
            # and the per-label cap never applied.
            if WM_MODE:
                wlabel = wm_bridge.sol_label()
                signer = None
            else:
                ws = db.wallets(self.identity_id, "sol")
                if not ws:
                    raise Denied("identity has no Solana wallet")
                wlabel = ws[0]["label"]
                signer = vault.load_sol(wlabel)

            payer = self._sol_addr()
            sim = solw.rpc(cfg, "simulateTransaction", [base64.b64encode(tx_bytes).decode(),
                                                       {"encoding": "base64", "sigVerify": False,
                                                        "replaceRecentBlockhash": True,
                                                        "accounts": {"encoding": "base64",
                                                                     "addresses": [payer]}}])
            if (sim or {}).get("value", {}).get("err"):
                raise Denied(f"solana simulation failed: {sim['value']['err']}")
            # Transaction value = the payer's balance delta before vs after simulation.
            # The payer account MUST be requested via the `accounts.addresses` config; without
            # it `value.accounts` is empty, post_lamports falls to 0, and value_est becomes
            # the wallet's whole balance (this once rejected a 0.001 SOL tx as "14.99 > cap").
            sim_accounts = ((sim.get("value") or {}).get("accounts") or [])
            post_lamports = 0
            if sim_accounts:
                post_lamports = int((sim_accounts[0] or {}).get("lamports", 0) or 0)
            try:
                bal = solw.rpc(cfg, "getBalance", [payer])
                pre_lamports = int(((bal or {}).get("value")) or 0)
            except Exception:  # noqa: BLE001
                pre_lamports = 0
            if pre_lamports and post_lamports:
                value_est = max(0, pre_lamports - post_lamports)
            else:
                # The simulation returned no accounts (old RPC / replaceRecentBlockhash):
                # do not guess the whole balance — use the fee floor so the cap still
                # acts as a minimum fence instead of a fake one.
                value_est = 0
            policy.check_value(cfg["name"], wlabel, max(value_est, 5000), 5000, 1)
            payload = gates.with_data(
                {"_kind": "tx", "chain": cfg["name"], "identity": self.identity_id,
                 "label": wlabel, "to": "solana-tx", "value": str(value_est)},
                base64.b64encode(tx_bytes).decode())
            if not gates.consume(payload):
                gates.require("tx", f"Solana transaction from {self._sol_addr()} ({'signAndSend' if method == 'signAndSendTransaction' else 'sign'})", payload)
            if WM_MODE:
                # A Solana signature = Ed25519 over message.serialize(), so the message
                # lane (siws) cannot be used. sol_sign_tx.py holds the key in the
                # vault and returns the already-signed tx.
                out = wm_bridge.sol_sign_transaction(tx_bytes)
                if out["address"] != self._sol_addr():
                    raise Denied(f"wm solana sign: signer address {out['address']} "
                                 f"!= injected address {self._sol_addr()}")
                signed = out["signed_b64"]
            else:
                if is_versioned:
                    # VersionedTransaction has no .sign(); the signature is computed
                    # over bytes(message) and the transaction is rebuilt.
                    from solders.transaction import VersionedTransaction as _Vtx
                    _sig = signer.sign_message(bytes(tx.message))
                    signed = base64.b64encode(bytes(_Vtx.populate(tx.message, [_sig]))).decode()
                else:
                    tx.sign([signer], tx.message.recent_blockhash)
                    signed = base64.b64encode(bytes(tx)).decode()
            if method == "signTransaction":
                return {"result": signed}
            sig = solw.rpc(cfg, "sendTransaction", [signed, {"encoding": "base64", "skipPreflight": False}])
            db.add_spend(cfg["name"], wlabel, max(value_est, 5000))
            db.event("tx", f"sol {sig}", self.identity_id, data={"chain": cfg["name"]})
            return {"result": sig}
        raise Denied(f"unsupported solana method {method}")


_SNAKE = {
    "eth_gasPrice": "gas_price", "eth_blockNumber": "block_number", "eth_getBalance": "get_balance",
    "eth_getTransactionCount": "get_transaction_count", "eth_getTransactionReceipt": "get_transaction_receipt",
}


def _b58decode(s: str) -> bytes:
    """Base58 decode (Bitcoin alphabet) — used for Solana signatures.

    The signature from siws_sign.py comes out base58; window.solana.signMessage
    returns a byte array. Decode locally so guards does not need base58
    as a dependency (the aa venv has it, but do not rely on that).
    """
    alphabet = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
    n = 0
    for ch in s:
        idx = alphabet.find(ch)
        if idx < 0:
            raise ValueError(f"invalid base58 character: {ch!r}")
        n = n * 58 + idx
    # a leading '1' = a zero byte
    pad = len(s) - len(s.lstrip("1"))
    body = n.to_bytes((n.bit_length() + 7) // 8, "big") if n else b""
    return b"\x00" * pad + body


def _decode_hex(msg) -> str:
    if isinstance(msg, str) and msg.startswith("0x"):
        try:
            return bytes.fromhex(msg[2:]).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            return msg
    return str(msg)
