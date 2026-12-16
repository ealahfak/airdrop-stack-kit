#!/usr/bin/env python3
"""Negative tests for the 16 Dec P1 re-audit (RANCANGAN-P1-20261216.md §1).

Offline: no network. Run: <venv-agent>/bin/python agent/tests/test-p1-20261216.py
"""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]          # <repo>/agent
REPO = ROOT.parent
HOME = Path(tempfile.mkdtemp(prefix="aa-p1-"))
PROOFS = Path(tempfile.mkdtemp(prefix="aa-p1-proofs-"))
os.environ["AIRDROP_HOME"] = str(HOME)
os.environ["HAT_PROOF_DIR"] = str(PROOFS)
os.environ["HAT_DB"] = str(HOME / "tracker.db")
os.environ.pop("HAT_VISION_EXTERNAL", None)
os.environ.pop("HAT_ALLOW_PRIVATE_URL", None)

sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(REPO / "scripts"))

from aa import vault  # noqa: E402
from aa.jsonio import Denied  # noqa: E402

_fails: list[str] = []


def case(name: str, fn) -> None:
    try:
        fn()
        print(f"PASS {name}")
    except Exception as e:  # noqa: BLE001
        _fails.append(name)
        print(f"FAIL {name}: {type(e).__name__}: {e}")


def t_vault_traversal() -> None:
    for bad in ("../../etc/passwd", "a/b", "a\\b", "..", ""):
        try:
            vault._path("evm", bad)
        except Denied:
            continue
        raise AssertionError(f"name {bad!r} must be rejected")
    assert vault._path("evm", "pikachu-1", ".json").name == "pikachu-1.json"


def t_url_guard() -> None:
    import hat_common as hc

    for bad in ("http://127.0.0.1:3112/api/health", "http://169.254.169.254/latest/meta-data",
                "file:///etc/passwd", "http://localhost:3112/", "ftp://example.com/x"):
        ok, why = hc.url_public(bad)
        assert not ok, f"{bad} must be rejected ({why})"
    assert hc.url_public("https://1.1.1.1/x")[0], "a public IP must be allowed"
    os.environ["HAT_ALLOW_PRIVATE_URL"] = "1"
    try:
        assert hc.url_public("http://127.0.0.1/x")[0], "the local-test override must work"
    finally:
        os.environ.pop("HAT_ALLOW_PRIVATE_URL", None)


def _load_exec():
    spec = importlib.util.spec_from_file_location("hat_exec_probe", REPO / "scripts/hat-exec.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def t_latest_proof_strict() -> None:
    m = _load_exec()
    now = time.time()
    other = PROOFS / "someoneelse_quest_1.png"
    other.write_bytes(b"\x89PNG\r\n\x1a\n")            # content is not read by latest_proof
    assert m.latest_proof(now - 5, "executor1") is None, "another identity's PNG must not be used"
    mine = PROOFS / "executor1_quest_2.png"
    mine.write_bytes(b"\x89PNG\r\n\x1a\n")
    assert m.latest_proof(now - 5, "executor1") == mine.name
    assert m.latest_proof(now - 5) in (other.name, mine.name)   # without identity: global is allowed


def t_proof_qa_consent() -> None:
    m = _load_exec()
    ok, why = m.proof_qa(None)
    assert ok is None and "external vision off" in why, (ok, why)
    os.environ["HAT_NO_VISION"] = "1"
    try:
        assert m.proof_qa(None)[1].startswith("vision disabled")
    finally:
        os.environ.pop("HAT_NO_VISION", None)


def t_gitignore_secrets() -> None:
    for name in (".env", "deploy.key", "server.pem", "id_rsa"):
        r = subprocess.run(["git", "check-ignore", "-q", name], cwd=REPO)
        assert r.returncode == 0, f"{name} is not ignored by .gitignore"
    r = subprocess.run(["git", "check-ignore", "-q", ".env.example"], cwd=REPO)
    assert r.returncode != 0, ".env.example must stay committable"


case("vault._path rejects traversal", t_vault_traversal)
case("url_public rejects internal targets", t_url_guard)
case("latest_proof without other-identity fallback", t_latest_proof_strict)
case("proof_qa opt-in external vision", t_proof_qa_consent)
case("gitignore covers secrets", t_gitignore_secrets)

total = 5
print(f"\n{total - len(_fails)}/{total} PASS" + (f" — failed: {', '.join(_fails)}" if _fails else ""))
shutil.rmtree(HOME, ignore_errors=True)
shutil.rmtree(PROOFS, ignore_errors=True)
sys.exit(1 if _fails else 0)
