#!/usr/bin/env python3
"""Uji negatif P0 audit 16 Desember 2026 (RANCANGAN-P0-AUDIT-20261216.md §1).

Offline: tidak menyentuh RPC/mainnet. decimals() token dipatch supaya cap bisa diuji.
Jalankan: <venv-agent>/bin/python agent/tests/test-p0-gate.py
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

HOME = Path(tempfile.mkdtemp(prefix="aa-p0-"))
os.environ["AIRDROP_HOME"] = str(HOME)          # sandbox: DB, .env, policy ada di sini
os.environ["AA_WALLET_MODE"] = "internal"        # jangan butuh wrapper wallet-management
os.environ.pop("AA_ALLOW_UNLIMITED_APPROVAL", None)
os.environ.pop("AA_ALLOW_OPERATOR_APPROVAL", None)
os.environ.pop("AA_GATE_OFF_ENABLE", None)
os.environ.pop("AA_GATE_SCOPE", None)
for _k in ("TG_REPORT_BOT_TOKEN", "TG_OWNER_BOT_TOKEN", "TG_OWNER_USER_ID"):
    os.environ.pop(_k, None)

from eth_abi import encode as abi_encode  # noqa: E402
from eth_utils import to_checksum_address  # noqa: E402

from aa import db, gates, policy, scam_check  # noqa: E402
from aa.browser import guards  # noqa: E402
from aa.browser import wm_bridge  # noqa: E402
from aa.jsonio import Denied, Gate  # noqa: E402
from aa.wallet import send as sender  # noqa: E402

TOKEN = to_checksum_address("0x" + "11" * 20)
SPENDER = to_checksum_address("0x" + "22" * 20)
CHAIN = "sepolia"
LABEL = "executor1"

_fails: list[str] = []


def case(name: str, fn) -> None:
    try:
        fn()
        print(f"PASS {name}")
    except Exception as e:  # noqa: BLE001
        _fails.append(name)
        print(f"FAIL {name}: {type(e).__name__}: {e}")


def expect_denied(fn, needle: str) -> None:
    try:
        fn()
    except Denied as e:
        assert needle.lower() in str(e).lower(), f"pesan tidak memuat '{needle}': {e}"
        return
    raise AssertionError("harus Denied, malah lolos")


def sft_calldata(approved: bool = True) -> str:
    return "0xa22cb465" + abi_encode(["address", "bool"], [SPENDER, approved]).hex()


# ---------- 1.1 unlimited approval ----------
def t_unlimited_denied() -> None:
    expect_denied(lambda: sender.approve(CHAIN, "id1", LABEL, TOKEN, SPENDER, amount=None),
                  "unlimited approval")


def t_unlimited_bypass_logged() -> None:
    orig = policy.check_token_amount
    policy.check_token_amount = lambda *a, **k: None   # bypass RPC decimals()
    os.environ["AA_ALLOW_UNLIMITED_APPROVAL"] = "1"
    try:
        sender._precheck(CHAIN, "id1", LABEL, TOKEN,
                         {"kind": "approve", "amount": str(2 ** 256 - 1), "target": SPENDER})
    finally:
        policy.check_token_amount = orig
        os.environ.pop("AA_ALLOW_UNLIMITED_APPROVAL", None)
    assert db.one("SELECT id FROM events WHERE kind='approval' ORDER BY id DESC"), "event approval tidak ditulis"


# ---------- 1.1 setApprovalForAll ----------
def t_sft_denied() -> None:
    expect_denied(lambda: sender.send(CHAIN, "id1", LABEL, TOKEN, calldata=sft_calldata(True)),
                  "setApprovalForAll")


def t_sft_gate_when_enabled() -> None:
    os.environ["AA_ALLOW_OPERATOR_APPROVAL"] = "1"
    try:
        sender.send(CHAIN, "id1", LABEL, TOKEN, calldata=sft_calldata(True))
    except Gate:
        return
    finally:
        os.environ.pop("AA_ALLOW_OPERATOR_APPROVAL", None)
    raise AssertionError("setApprovalForAll harus minta gate, malah lolos")


# ---------- 1.1 cap token ----------
def t_token_cap() -> None:
    orig = policy.token_decimals
    policy.token_decimals = lambda name, token: 6      # token 6 desimal (USDC-like)
    try:
        try:
            policy.check_token_amount(CHAIN, TOKEN, 3_000_000, LABEL)  # 3 unit > cap 1 → harus tolak
        except Denied as e:
            assert "per-tx cap" in str(e), e
        else:
            raise AssertionError("amount di atas cap token harus Denied")
        policy.check_token_amount(CHAIN, TOKEN, 500_000, LABEL)        # 0.5 unit → lolos
    finally:
        policy.token_decimals = orig


def t_token_daily_cap() -> None:
    orig = policy.token_decimals
    policy.token_decimals = lambda name, token: 6
    try:
        db.add_spend(CHAIN, policy.token_key(LABEL, TOKEN), 9_500_000)   # 9.5 unit hari ini
        expect_denied(lambda: policy.check_token_amount(CHAIN, TOKEN, 1_000_000, LABEL),
                      "daily token cap")
    finally:
        policy.token_decimals = orig


# ---------- 1.4 gate scope ----------
def t_gate_scope() -> None:
    os.environ["AA_GATE_OFF_ENABLE"] = "1"
    policy.set_gate_scope("mati")
    assert policy.gate_scope() == "mati"
    assert policy.needs_gate("tx", mainnet=True)[0] is True, "mainnet harus tetap gate walau scope mati"
    assert policy.needs_gate("tx", mainnet=False, contract_ok=True)[0] is False, "testnet harus lolos"
    assert policy.needs_gate("sign_typed", mainnet=True, risky=True)[0] is True
    assert db.one("SELECT id FROM events WHERE kind='gate_scope' ORDER BY id DESC"), "event gate_scope tidak ditulis"
    # tanpa penanda operator, scope mati harus diabaikan (fail-safe)
    os.environ.pop("AA_GATE_OFF_ENABLE", None)
    assert policy.gate_scope() == "mainnet"
    assert policy.needs_gate("tx", mainnet=True)[0] is True
    assert policy.needs_gate("tx", mainnet=False, contract_ok=True)[0] is False   # balanced testnet
    os.environ["AA_GATE_SCOPE"] = "mainnet"


# ---------- 1.2 hash payload utuh ----------
def t_payload_hash_full() -> None:
    head = "0x" + "aa" * 2000          # 4002 char pertama identik
    a = gates.with_data({"k": 1}, head + "bb")
    b = gates.with_data({"k": 1}, head + "cc")
    assert a["data_len"] == len(head + "bb") and len(a["data_sha256"]) == 16
    assert gates._hash(a) != gates._hash(b), "dua payload beda harus punya hash beda"


# ---------- 1.3 eth_sendTransaction (jalur browser) ----------
def _bridge():
    class B:  # stub browser: guard hanya butuh identity_id + chain
        identity_id = "id1"
        chain = CHAIN

    return guards.WalletBridge(B())


def t_evm_tx_guards() -> None:
    orig_mode, orig_check = guards.WM_MODE, scam_check.check_url
    orig_al = policy.allowlisted_contract
    sent: list = []
    guards.WM_MODE = True                                    # paksa jalur WM (tanpa wrapper nyata)
    wm_bridge.wm_address = lambda: "0x" + "33" * 20
    wm_bridge.send = lambda chain, to, value, calldata="0x": (sent.append((to, value, calldata)), {"tx": "0xabc"})[1]
    try:
        # A: origin drainer → Denied
        scam_check.check_url = lambda url, deep=False: {"verdict": "bad", "reasons": ["fake"], "score": 90}
        expect_denied(lambda: _bridge()._evm_sync("drainer.xyz", "eth_sendTransaction",
                                                  [{"to": TOKEN, "value": "0x0", "data": "0x"}]), "drainer")
        # B: origin ok, tx testnet ke kontrak TIDAK allowlist → Gate (bukan auto)
        scam_check.check_url = lambda url, deep=False: {"verdict": "ok", "reasons": [], "score": 0}
        policy.allow_domain("good.xyz")
        try:
            _bridge()._evm_sync("good.xyz", "eth_sendTransaction",
                                [{"to": TOKEN, "value": "0x0", "data": "0x1234"}])
        except Gate:
            pass
        else:
            raise AssertionError("tx ke kontrak tak allowlist harus Gate")
        # C: kontrak allowlist → langsung jalan + jejak origin
        policy.allowlisted_contract = lambda name, addr: True
        b = _bridge()
        out = b._evm_sync("good.xyz", "eth_sendTransaction",
                          [{"to": TOKEN, "value": "0x0", "data": "0x99"}])
        assert out.get("result") == "0xabc" and sent, out
        assert any(e.get("kind") == "tx" and e.get("origin") == "good.xyz" for e in b._events), b._events
    finally:
        guards.WM_MODE = orig_mode
        scam_check.check_url = orig_check
        policy.allowlisted_contract = orig_al


case("1.1 approve(None) ditolak", t_unlimited_denied)
case("1.1 bypass unlimited dicatat", t_unlimited_bypass_logged)
case("1.1 setApprovalForAll ditolak", t_sft_denied)
case("1.1 setApprovalForAll + env → gate", t_sft_gate_when_enabled)
case("1.1 cap token per-tx", t_token_cap)
case("1.1 cap token harian", t_token_daily_cap)
case("1.3 tx browser: drainer / gate / allowlist", t_evm_tx_guards)
case("1.4 scope mati vs mainnet", t_gate_scope)
case("1.2 hash payload utuh", t_payload_hash_full)

total = 9
print(f"\n{total - len(_fails)}/{total} PASS" + (f" — gagal: {', '.join(_fails)}" if _fails else ""))
shutil.rmtree(HOME, ignore_errors=True)
sys.exit(1 if _fails else 0)
