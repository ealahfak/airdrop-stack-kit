#!/usr/bin/env python3
"""Per-template budget tests (RANCANGAN-budget-fleksibel-20261216.md §6).

Offline: decimals() & RPC are patched. Run: <venv-agent>/bin/python agent/tests/test-budget.py
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

HOME = Path(tempfile.mkdtemp(prefix="aa-budget-"))
os.environ["AIRDROP_HOME"] = str(HOME)
os.environ["AA_WALLET_MODE"] = "internal"
for _k in ("AA_ALLOW_UNLIMITED_APPROVAL", "AA_ALLOW_OPERATOR_APPROVAL", "AA_GATE_OFF_ENABLE"):
    os.environ.pop(_k, None)
for _k in ("TG_REPORT_BOT_TOKEN", "TG_OWNER_BOT_TOKEN", "TG_OWNER_USER_ID"):
    os.environ.pop(_k, None)

from eth_utils import to_checksum_address  # noqa: E402

from aa import budget, db, gates, policy  # noqa: E402
from aa.jsonio import Denied, Gate  # noqa: E402
from aa.wallet import send as sender  # noqa: E402

TOKEN = to_checksum_address("0x" + "44" * 20)
TOKEN_B = to_checksum_address("0x" + "55" * 20)
SPENDER = to_checksum_address("0x" + "66" * 20)
CHAIN, LABEL, DEC = "sepolia", "executor1", 6      # 6-decimal token
UNIT = 10 ** DEC

_fails: list[str] = []


def case(name: str, fn) -> None:
    try:
        fn()
        print(f"PASS {name}")
    except Exception as e:  # noqa: BLE001
        _fails.append(name)
        print(f"FAIL {name}: {type(e).__name__}: {e}")


def _patch_decimals():
    policy.token_decimals = lambda name, token: DEC


def t_no_budget_block() -> None:
    budget.activate({"id": "plain", "steps": []})
    assert budget.active() is None, "no budget block → state must stay off"
    assert budget.verdict(TOKEN, 5 * UNIT, DEC) == ("auto", ""), "no budget → auto (chain cap)"
    assert not budget.FILE.exists(), "a template without budget must not write a baseline"


def t_gate_when_no_baseline() -> None:
    budget.activate({"id": "q1", "budget": {"approve_max": "auto"}})
    v, why = budget.verdict(TOKEN, 5 * UNIT, DEC)
    assert v == "gate" and "baseline" in why, (v, why)
    assert not budget.FILE.exists(), "the baseline must not exist before approval"


def t_auto_within_baseline() -> None:
    budget.activate({"id": "q2", "budget": {"approve_max": "auto"}})
    budget.learn(TOKEN, 5 * UNIT, DEC)
    assert budget.verdict(TOKEN, 5 * UNIT, DEC)[0] == "auto"
    assert budget.verdict(TOKEN, 7 * UNIT, DEC)[0] == "auto", "≤ 1.5× baseline must be auto"
    assert budget.verdict(TOKEN, 8 * UNIT, DEC)[0] == "gate", "> 1.5× baseline must gate"
    data = json.loads(budget.FILE.read_text())
    assert data["q2"][TOKEN.lower()]["amount"] == 5.0 and data["q2"][TOKEN.lower()]["runs"] == 1
    assert oct(budget.FILE.stat().st_mode)[-3:] == "600", "baseline must be 0600"


def t_token_scope() -> None:
    budget.activate({"id": "q3", "budget": {"approve_max": "auto", "token": TOKEN}})
    assert budget.verdict(TOKEN, 1, DEC)[0] == "gate"        # q3 has no baseline yet
    v, why = budget.verdict(TOKEN_B, 1, DEC)
    assert v == "gate" and "berwenang" in why, (v, why)


def t_explicit_cap() -> None:
    budget.activate({"id": "q4", "budget": {"approve_max": 2}})
    assert budget.verdict(TOKEN, 2 * UNIT, DEC)[0] == "auto"
    v, why = budget.verdict(TOKEN, 3 * UNIT, DEC)
    assert v == "deny" and "template" in why, (v, why)


def t_ttl() -> None:
    budget.activate({"id": "q5", "budget": {"approve_max": "auto"}})
    old = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 40 * 86400))
    data = json.loads(budget.FILE.read_text()) if budget.FILE.exists() else {}
    data["q5"] = {TOKEN.lower(): {"amount": 5.0, "decimals": DEC, "runs": 2, "seen_at": old}}
    budget.FILE.write_text(json.dumps(data))
    v, why = budget.verdict(TOKEN, 1 * UNIT, DEC)
    assert v == "gate" and "baseline" in why, "a 40-day-old baseline must be ignored"


def t_precheck_gate_and_learn() -> None:
    _patch_decimals()
    budget.activate({"id": "q6", "budget": {"approve_max": "auto"}})
    dec = {"kind": "approve", "amount": str(500_000), "target": SPENDER}   # 0.5 units < chain cap 1
    try:
        sender._precheck(CHAIN, "id1", LABEL, TOKEN, dec)
    except Gate:
        pass
    else:
        raise AssertionError("without a baseline, _precheck must raise Gate")
    payload = {"chain": CHAIN, "identity": "id1", "label": LABEL, "to": TOKEN,
               "amount": "500000", "template": "q6"}
    db.execute("INSERT INTO gates(kind,summary,payload,payload_hash,code_hash,status,created_at)"
               " VALUES(?,?,?,?,?,?,?)",
               ("budget", "test", json.dumps(payload), gates._hash({**payload, "_kind": "budget"}),
                "x", "approved", db.now()))
    sender._precheck(CHAIN, "id1", LABEL, TOKEN, dec)      # gate APPROVED → must pass + learn
    data = json.loads(budget.FILE.read_text())
    assert data["q6"][TOKEN.lower()]["amount"] == 0.5, data
    assert budget.verdict(TOKEN, 600_000, DEC)[0] == "auto", "a 0.5 baseline must allow 0.6"


def t_activate_resets() -> None:
    budget.activate({"id": "a", "budget": {"approve_max": 1}})
    assert budget.active() is not None
    budget.activate({"id": "b"})           # next quest without a budget
    assert budget.active() is None, "run_daily: state must reset per quest"


case("§6.1 no budget block → old behavior", t_no_budget_block)
case("§6.2 empty baseline → gate", t_gate_when_no_baseline)
case("§6.3 baseline 5 units: 5/7 auto, 8 gate (+0600)", t_auto_within_baseline)
case("§6.4 token out of scope → gate", t_token_scope)
case("§6.5 numeric approve_max: 2 auto, 3 deny", t_explicit_cap)
case("§6.6 40-day-old baseline → gate", t_ttl)
case("§6.7 _precheck: gate then learn after ACC", t_precheck_gate_and_learn)
case("§6.8 activate resets between quests", t_activate_resets)

total = 8
print(f"\n{total - len(_fails)}/{total} PASS" + (f" — failed: {', '.join(_fails)}" if _fails else ""))
shutil.rmtree(HOME, ignore_errors=True)
sys.exit(1 if _fails else 0)
