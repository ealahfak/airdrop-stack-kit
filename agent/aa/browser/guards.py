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

# WM-1 bridge: AA_WALLET_MODE=wm → sign/tx jalan lewat wrapper wallet-management
# (kunci tetap di keystore Foundry), BUKAN vault aa. Connect guard + policy aa
# tetap jalan DI ATAS wrapper — dua lapis, bukan pengganti.
_os = __import__("os")
_WM_ENV = _os.environ.get("AA_WALLET_MODE", "wm").strip().lower()
# Default = wm (keystore Foundry). Matikan eksplisit: AA_WALLET_MODE=internal|aa|vault|off|0|false.
# Sumber kebenaran tunggal ada di vault.wm_mode() supaya jalur browser dan jalur
# CLI (`aa sign`, `aa wallet send`) tidak bisa berbeda pendapat soal mode.
#
# FAIL-CLOSED. Dulu `vault.wm_mode() and os.path.exists(WM)` — kalau wrapper
# wallet-management hilang/berpindah path, WM_MODE diam-diam jadi False dan semua
# jalur jatuh ke burner vault aa tanpa satu pun peringatan. Burner itu tidak boleh
# dipakai untuk kerja nyata (aturan operator: wallet hanya lewat wallet-management),
# jadi keadaannya harus BERISIK dan MENOLAK, bukan turun diam-diam.
_WM_REQ = vault.wm_mode()
WM_MODE = _WM_REQ and _os.path.exists(wm_bridge.WM)
if _WM_REQ and not WM_MODE:
    raise SystemExit(
        "guards: AA_WALLET_MODE meminta jalur wallet-management, tapi wrapper tidak ada:\n"
        f"  {wm_bridge.WM}\n"
        "  Menolak jalan — fallback ke burner vault aa DINONAKTIFKAN (aturan operator:\n"
        "  wallet hanya lewat wallet-management).\n"
        "  Perbaiki path wrapper, atau matikan jalur WM eksplisit bila memang mau vault aa:\n"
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
            # Mode WM: label yang sah adalah label wallet-management, bukan baris
            # tabel `wallets` aa (yang di mode WM hanya berisi burner terarsip).
            # Tanpa cabang ini, quest/deploy gagal "identity has no EVM wallet"
            # walau wallet WM jelas ada — bug yang sama pernah diperbaiki di
            # testnet/deploy.py tapi terlewat di sini.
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
                log.warning("wm solana address gagal (%s) — fallback kosong", e)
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
            policy.origin_trust(origin)  # ACC sekali per origin, walau TLD verdict warn
            return False
        return True

    def _evm_sync(self, origin: str, method: str, params: list) -> dict:
        if method == "eth_accounts":
            # Izin per-origin (wallet_perms): situs yang loginnya client-side (wagmi
            # menyimpan wagmi.store, nol cookie — kartu #20) memanggil eth_accounts
            # saat reload. Tanpa izin tersimpan jawabannya [] → situs logout dan
            # "connect tidak durabel" padahal wallet-nya sama.
            return {"result": [self.address]} if wallet_perms.has(self.identity_id, origin) else {"result": []}
        if method in ("eth_chainId", "net_version"):
            cid = int(chains.cfg(self.chain)["chain_id"])
            return {"result": hex(cid) if method == "eth_chainId" else str(cid)}
        if method == "wallet_getPermissions":
            return {"result": [{"parentCapability": "eth_accounts"}]} if wallet_perms.has(self.identity_id, origin) else {"result": []}
        if method in ("wallet_requestPermissions", "eth_requestAccounts"):
            v = self._guard(origin)
            if self._needs_connect_gate(origin, v):
                gates.require("connect", f"Connect wallet {self.address} ke {origin} "
                                         f"(scam_check={v['verdict']}: {'; '.join(v['reasons']) or 'clean'})",
                              {"_kind": "connect", "identity_id": self.identity_id, "origin": origin})
            # Gate lolos (atau origin sudah trusted) = izin tersimpan per origin.
            # Inilah yang membuat reload situs client-side login tidak logout.
            wallet_perms.grant(self.identity_id, origin, self.address)
            return {"result": [self.address]}
        if method == "wallet_addEthereumChain":
            # F6: situs meminta jaringan baru (mis. LitVM 4441). Validasi + tulis overlay
            # wallet-management (RPC check, tolak mainnet) lalu merge ke policy runtime,
            # supaya switch/sign di proses yang sama langsung mengenalinya.
            from . import chain_add
            spec = (params or [{}])[0]
            # F-01 (audit 14 Des): origin drainer check WAJIB sebelum chain didaftarkan.
            # Dulu jalur ini lolos tanpa _guard → situs jahat bisa menyuntik metadata
            # chain dan menandai chain mainnet sebagai testnet.
            self._guard(origin)
            try:
                out = chain_add.wallet_add_chain(spec)
            except chain_add.ChainAddError as e:
                raise Denied(f"add chain ditolak: {e}")
            self.chain = out["key"]
            self.b.chain = out["key"]
            db.event("chain", f"dApp menambah chain {out['key']} ({out['chainId']})", self.identity_id)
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
            # Cabang WM dulu melewati SEMUA penjagaan yang jalur burner punya:
            # scam_check, allowlist origin, dan gate ACC. Artinya situs drainer
            # yang belum di-allowlist bisa minta tanda tangan tanpa satu pun
            # pemeriksaan — lebih lemah dari jalur burner. Sekarang disamakan.
            v = self._guard(origin)
            if self._needs_connect_gate(origin, v):
                gates.require("connect", f"Connect wallet {self.address} ke {origin} "
                                         f"(scam_check={v['verdict']}: {'; '.join(v['reasons']) or 'clean'})",
                              {"_kind": "connect", "identity_id": self.identity_id, "origin": origin})
            summary = signer.summarize_message(text)
            gate, _reasons = policy.needs_gate("sign_text", identity_id=self.identity_id)
            if gate:
                gates.require("sign_text",
                              f"Sign message di {origin} ({summary['chars']} chars)\n{text[:280]}",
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
            # Sama seperti personal_sign: cabang WM dulu tanpa scam_check/allowlist/ACC.
            v = self._guard(origin)
            if self._needs_connect_gate(origin, v):
                gates.require("connect", f"Connect wallet {self.address} ke {origin} "
                                         f"(scam_check={v['verdict']}: {'; '.join(v['reasons']) or 'clean'})",
                              {"_kind": "connect", "identity_id": self.identity_id, "origin": origin})
            s = signer.summarize_typed(typed if isinstance(typed, dict) else json.loads(typed))
            mainnet = int(s.get("chain_id") or 1) in (1, 8453, 10, 42161, 137, 56)
            gate, _reasons = policy.needs_gate("sign_typed", risky=s["risky"], mainnet=mainnet)
            if gate:
                detail = (f"Typed data {s['primary']} di {origin} chain={s.get('chain_id')}\n"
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
            # Audit 16 Des (P0 #3): cabang ini dulu TANPA scam_check/allowlist/connect
            # dan meng-hardcode contract_ok=True, jadi situs drainer bisa minta tx dan
            # kontrak tak dikenal di testnet lolos tanpa ACC. Sekarang sama dengan
            # personal_sign / typed data.
            v = self._guard(origin)
            if self._needs_connect_gate(origin, v):
                gates.require("connect", f"Connect wallet {self.address} ke {origin} "
                                         f"(scam_check={v['verdict']}: {'; '.join(v['reasons']) or 'clean'})",
                              {"_kind": "connect", "identity_id": self.identity_id, "origin": origin})
            payload = gates.with_data(
                {"_kind": "tx", "chain": self.chain, "identity": self.identity_id,
                 "label": self.label, "to": to, "value": str(value)}, data or "0x")
            if WM_MODE:
                # Gate WAJIB di sini juga: jalur browser sebelumnya memanggil
                # wm_bridge.send langsung, jadi tx mainnet dari dApp bisa lolos
                # tanpa ACC operator. Aturan: testnet langsung, mainnet gate.
                if not gates.consume(payload):
                    want, reasons = policy.needs_gate(
                        "tx", mainnet=not policy.chain(self.chain).get("testnet"),
                        contract_ok=policy.allowlisted_contract(self.chain, to))
                    if want:
                        gates.require(
                            "tx", f"dApp tx {self.chain} → {to} value {value} dari {self.label}"
                                  f" (alasan: {'; '.join(reasons)})", payload)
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
                raise Denied(f"wm solana address gagal: {type(e).__name__}: {e}")
        ws = db.wallets(self.identity_id, "sol")
        if not ws:
            raise Denied("identity has no Solana wallet")
        return ws[0]["address"]

    def _sol_sync(self, origin: str, method: str, params: list) -> dict:
        from solders.transaction import Transaction

        v = self._guard(origin)
        if method in ("connect", "wallet_requestPermissions", "eth_requestAccounts"):
            if self._needs_connect_gate(origin, v):
                gates.require("connect", f"Connect Solana wallet {self._sol_addr()} ke {origin} "
                                         f"(scam_check={v['verdict']})",
                              {"_kind": "connect", "identity_id": self.identity_id, "origin": origin,
                               "chain_family": "sol"})
            return {"result": {"publicKey": self._sol_addr()}}
        if method in ("disconnect",):
            return {"result": None}
        if method == "signMessage":
            raw = params[0]
            data = bytes(raw) if isinstance(raw, list) else base64.b64decode(raw)
            # Sama seperti EVM: cabang WM dulu menandatangani pesan arbitrer tanpa
            # gate apa pun. SiWS login aman, tapi pesan yang sama bisa berupa
            # persetujuan transaksi/otorisasi — jadi harus lewat ACC juga.
            gate, _reasons = policy.needs_gate("sign_text", identity_id=self.identity_id)
            if gate:
                preview = data.decode("utf-8", "replace")[:280]
                gates.require("sign_text",
                              f"Sign Solana message di {origin} ({len(data)} bytes)\n{preview}",
                              {"_kind": "sign_text", "identity_id": self.identity_id,
                               "label": self.label, "message": preview, "origin": origin,
                               "chain_family": "sol"})
            if WM_MODE:
                out = wm_bridge.sol_sign(data)
                sig_b58 = out["signature"]
                # Phantom mengembalikan signature sebagai array byte, bukan base58.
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

            # Wallet-adapter mengirim transaksi legacy ATAU versioned (MessageV0).
            # `Transaction.from_bytes` melempar ValueError untuk versioned, jadi
            # parse harus mencoba keduanya — dulu versioned bikin jalur ini crash
            # sebelum sempat ditandatangani.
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
                    raise Denied(f"solana: transaksi tidak bisa dibaca (legacy/versioned): {e}")

            # Penanda tangan HARUS wallet kita. Tanpa cek ini, transaksi yang
            # dibangun untuk wallet lain tetap ditandatangani dan dibayari kita.
            # Legacy dan versioned sama-sama menaruh signer di awal account_keys
            # (header.num_required_signatures menentukan berapa banyak).
            try:
                n_sig = int(tx.message.header.num_required_signatures)
                required = [str(k) for k in tx.message.account_keys[:n_sig]]
            except Exception:  # noqa: BLE001
                required = []
            me = self._sol_addr()
            if required and me not in required:
                raise Denied(f"solana: wallet {me} bukan penanda tangan transaksi "
                             f"(penanda tangan: {', '.join(required[:3])}) — tolak")

            # Label untuk policy/spend: di mode WM tidak ada baris DB wallet, jadi
            # pakai label vault. Tanpa ini policy.check_value dipanggil dengan label
            # kosong dan cap per-label tidak pernah kena.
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
            # Nilai transaksi = selisih saldo pembayar sebelum vs sesudah simulasi.
            # Akun pembayar HARUS diminta lewat config `accounts.addresses`; tanpa itu
            # `value.accounts` kosong, post_lamports jatuh ke 0, dan value_est menjadi
            # seluruh saldo wallet (pernah menolak tx 0.001 SOL karena "14.99 > cap").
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
                # Simulasi tidak mengembalikan akun (RPC lama / replaceRecentBlockhash):
                # jangan tebak seluruh saldo — pakai lantai biaya supaya cap tetap
                # berlaku sebagai pagar minimum, bukan pagar palsu.
                value_est = 0
            policy.check_value(cfg["name"], wlabel, max(value_est, 5000), 5000, 1)
            payload = gates.with_data(
                {"_kind": "tx", "chain": cfg["name"], "identity": self.identity_id,
                 "label": wlabel, "to": "solana-tx", "value": str(value_est)},
                base64.b64encode(tx_bytes).decode())
            if not gates.consume(payload):
                gates.require("tx", f"Solana transaction dari {self._sol_addr()} ({'signAndSend' if method == 'signAndSendTransaction' else 'sign'})", payload)
            if WM_MODE:
                # Signature Solana = Ed25519 atas message.serialize(), jadi lane
                # message (siws) tidak bisa dipakai. sol_sign_tx.py memegang kunci
                # di vault dan mengembalikan tx yang sudah ditandatangani.
                out = wm_bridge.sol_sign_transaction(tx_bytes)
                if out["address"] != self._sol_addr():
                    raise Denied(f"wm solana sign: alamat penanda tangan {out['address']} "
                                 f"!= alamat yang di-inject {self._sol_addr()}")
                signed = out["signed_b64"]
            else:
                if is_versioned:
                    # VersionedTransaction tidak punya .sign(); signature dihitung
                    # atas bytes(message) lalu transaksi dibangun ulang.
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
    """Base58 decode (Bitcoin alphabet) — dipakai untuk signature Solana.

    Signature dari siws_sign.py keluar base58; window.solana.signMessage
    mengembalikan array byte. Decode lokal supaya guards tidak butuh base58
    sebagai dependency (aa venv punya, tapi jangan bergantung).
    """
    alphabet = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
    n = 0
    for ch in s:
        idx = alphabet.find(ch)
        if idx < 0:
            raise ValueError(f"karakter base58 tidak valid: {ch!r}")
        n = n * 58 + idx
    # leading '1' = byte nol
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
