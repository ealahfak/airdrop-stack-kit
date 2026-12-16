"""Contract deployment for testnet activity (ERC20 / ERC721 / counter).

Uses Foundry when installed (fast, tested), otherwise `solc --standard-json`. The key
is handed to forge via `--private-key` (local process only) and never logged.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from .. import db, gates, guard, policy
from ..jsonio import Denied
from ..log import get_logger
from ..wallet import send as sender

log = get_logger("deploy")

SOURCES = {
    "counter": """// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;
contract Counter {
    uint256 public count;
    function increment() external { count += 1; }
}
""",
    "erc20": """// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;
contract TestToken {
    string public name = "Test Token";
    string public symbol = "TEST";
    uint8 public decimals = 18;
    uint256 public totalSupply = 1_000_000 ether;
    mapping(address => uint256) public balanceOf;
    mapping(address => mapping(address => uint256)) public allowance;
    event Transfer(address indexed from, address indexed to, uint256 value);
    constructor() { balanceOf[msg.sender] = totalSupply; emit Transfer(address(0), msg.sender, totalSupply); }
    function transfer(address to, uint256 v) external returns (bool) {
        balanceOf[msg.sender] -= v; balanceOf[to] += v; emit Transfer(msg.sender, to, v); return true;
    }
    function approve(address s, uint256 v) external returns (bool) { allowance[msg.sender][s] = v; return true; }
}
""",
    "erc721": """// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;
contract TestNFT {
    string public name = "Test NFT";
    string public symbol = "TNFT";
    uint256 public nextId;
    mapping(uint256 => address) public ownerOf;
    mapping(address => uint256) public balanceOf;
    function mint() external {
        uint256 id = nextId++;
        ownerOf[id] = msg.sender; balanceOf[msg.sender] += 1;
    }
}
""",
}


def _foundry_bin() -> list[str]:
    """Extra PATH locations where Foundry usually gets installed.

    `shutil.which` only sees the caller's PATH. On this host Foundry sits in
    ~/.foundry/bin but not on PATH, so `aa testnet deploy` reported
    "no solc/forge installed" while forge 1.8.5 was installed. Candidates are tried
    in order; the first one that exists wins.
    """
    cands = [
        Path.home() / ".foundry" / "bin",
        Path("./.foundry/bin"),
        Path("/usr/local/bin"),
    ]
    env = os.environ.get("FOUNDRY_BIN")
    if env:
        cands.insert(0, Path(env))
    return [str(p) for p in cands if (p / "forge").exists() or (p / "solc").exists()]


def _which(name: str) -> str | None:
    """shutil.which + fallback to the known Foundry directories."""
    found = shutil.which(name)
    if found:
        return found
    for d in _foundry_bin():
        p = os.path.join(d, name)
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return None


def toolchain() -> str | None:
    if _which("forge"):
        return "forge"
    if _which("solc"):
        return "solc"
    return None


def compile_solc(src: str) -> tuple[str, str]:
    inp = {"language": "Solidity", "sources": {"C.sol": {"content": src}},
           "settings": {"optimizer": {"enabled": True, "runs": 200},
                        "outputSelection": {"*": {"*": ["abi", "evm.bytecode.object"]}}}}
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "in.json"
        p.write_text(json.dumps(inp))
        solc_bin = _which("solc") or "solc"
        out = subprocess.run([solc_bin, "--standard-json"], input=json.dumps(inp), capture_output=True,
                             text=True, timeout=180, cwd=td)
    try:
        data = json.loads(out.stdout)
        contracts = data["contracts"]["C.sol"]
        name = next(iter(contracts))
        return "0x" + contracts[name]["evm"]["bytecode"]["object"], json.dumps(contracts[name]["abi"])
    except (ValueError, KeyError) as e:
        raise Denied(f"solc failed: {e} {out.stderr[:400]}")


def _pick_artifact(data: dict, name: str) -> dict:
    """Pull the {abi, bytecode} of one contract out of `forge build --json` output.

    Foundry 1.8.5 answers with a nested shape, not a flat name->artifact map:
        {"contracts": {"<path>": {"<Name>": [
            {"contract": {"abi": [...], "evm": {"bytecode": {"object": "0x.."}}},
             "version": "0.8.30", ...}]}}}
    Three shapes are handled so nothing breaks when the Foundry format changes:
      1. contracts[path][Name] = [ {contract: {abi, evm:{bytecode:{object}}}} ]
      2. contracts[path][Name] = {abi, bytecode:{object}}      (another variant)
      3. {abi, bytecode} or {Name: {...}}                      (out/<Name>.json)
    Always returns a dict with the keys "abi" and "bytecode" (hex string).
    """
    if not isinstance(data, dict):
        raise Denied(f"forge output is not a JSON object (got {type(data).__name__})")

    def _norm(art) -> dict | None:
        """Normalise one artifact into {abi, bytecode} or None."""
        if isinstance(art, list):
            for item in art:
                got = _norm(item)
                if got:
                    return got
            return None
        if not isinstance(art, dict):
            return None
        # bentuk berlapis: {"contract": {"abi":…, "evm": {"bytecode": {"object":…}}}}
        if "contract" in art and isinstance(art["contract"], dict):
            return _norm(art["contract"])
        bc = art.get("bytecode")
        if isinstance(bc, dict):
            bc = bc.get("object")
        if not bc:
            evm = art.get("evm")
            if isinstance(evm, dict):
                ebc = evm.get("bytecode")
                bc = ebc.get("object") if isinstance(ebc, dict) else ebc
        abi = art.get("abi")
        if bc and abi is not None:
            return {"abi": abi, "bytecode": bc}
        return None

    contracts = data.get("contracts")
    if isinstance(contracts, dict):
        for _path, per_file in contracts.items():
            if not isinstance(per_file, dict):
                continue
            if name in per_file:
                got = _norm(per_file[name])
                if got:
                    return got
        # the name may differ (e.g. a suffix) — take the one that has bytecode
        for _path, per_file in contracts.items():
            if not isinstance(per_file, dict):
                continue
            for _cname, art in per_file.items():
                got = _norm(art)
                if got:
                    return got

    for key in (name, "contract"):
        if key in data:
            got = _norm(data[key])
            if got:
                return got
    got = _norm(data)
    if got:
        return got
    raise Denied(f"artifact '{name}' not found in the forge output")


def compile_forge(src: str, kind: str) -> tuple[str, str]:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "src").mkdir()
        name = "Counter" if kind == "counter" else "TestToken" if kind == "erc20" else "TestNFT"
        (root / "src" / f"{name}.sol").write_text(src)
        (root / "foundry.toml").write_text('[profile.default]\nsrc = "src"\nout = "out"\n')
        forge_bin = _which("forge") or "forge"
        r = subprocess.run([forge_bin, "build", "--json"], cwd=td, capture_output=True, text=True, timeout=300)
        if r.returncode != 0:
            raise Denied(f"forge build failed: {r.stderr[:400]}")
        try:
            data = json.loads(r.stdout) if r.stdout.strip().startswith("{") else None
            if data is None:
                art = next((root / "out").rglob(f"{name}.json"))
                data = json.loads(art.read_text())
            entry = _pick_artifact(data, name)
            return entry["bytecode"], json.dumps(entry["abi"])
        except (StopIteration, ValueError, KeyError) as e:
            raise Denied(f"cannot read forge artifacts: {e}")


def run(chain: str, identity_id: str, kind: str = "erc20", args: dict | None = None) -> dict:
    guard.check_kill()
    if not policy.chain(chain).get("testnet") and not policy.cfg().get("allow_deploy_mainnet", False):
        raise Denied("mainnet deploy disabled (allow_deploy_mainnet: false)")
    if kind not in SOURCES:
        raise Denied(f"unknown contract kind {kind}")
    # Wallet label: WM mode always uses `Executor1` (the bridge default) — the aa vault holds
    # an archived burner, so db.wallets() is empty and deploy used to fail with
    # "identity has no EVM wallet" even though the WM wallet existed.
    from .. import vault as _vault

    if _vault.wm_mode():
        from ..browser import wm_bridge

        label = (args or {}).get("label") or wm_bridge.WM_LABEL
        try:
            wm_bridge.wm_address(label)      # fail fast when the label does not exist
        except Exception as e:  # noqa: BLE001
            raise Denied(f"WM mode: wallet '{label}' cannot be used: {str(e)[:160]}") from e
    else:
        ws = db.wallets(identity_id, "evm")
        if not ws:
            raise Denied("identity has no EVM wallet")
        label = (args or {}).get("label") or ws[0]["label"]
    src = SOURCES[kind]
    tool = toolchain()
    if not tool:
        raise Denied("no solc/forge installed — `brew install foundry` or `npm i -g solc`")
    bytecode, abi = (compile_forge(src, kind) if tool == "forge" else compile_solc(src))
    if not bytecode:
        raise Denied("empty bytecode from compiler")
    if not bytecode.startswith("0x"):
        bytecode = "0x" + bytecode

    payload = {"_kind": "deploy", "chain": chain, "identity": identity_id, "kind": kind, "label": label}
    if not gates.consume(payload):
        want, reasons = policy.needs_gate("deploy", chain=chain, mainnet=not policy.chain(chain).get("testnet"))
        if want:
            gates.require("deploy", f"Deploy {kind} on {chain} from {label} ({len(bytecode)//2} bytes)\n"
                                    f"reason: {'; '.join(reasons)}", payload)
    out = sender.send(chain, identity_id, label, to=None, calldata=bytecode,
                      broadcast=True, via="deploy", contract_creation=True)
    db.event("deploy", f"{kind} {out.get('tx')}", identity_id)
    return {**out, "kind": kind, "abi": json.loads(abi), "source_bytes": len(src)}


def status() -> dict:
    return {"forge": bool(_which("forge")), "solc": bool(_which("solc")),
            "kinds": list(SOURCES)}
