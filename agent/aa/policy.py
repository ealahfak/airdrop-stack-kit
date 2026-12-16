"""Policy engine: modes, caps, allowlists and the one place that says yes/no.

Modes
  safe      every funding/sign/connect step needs an approval code
  balanced  testnet inside caps is automatic; mainnet + permits + unknown contracts gate
  turbo     everything inside caps is automatic (still hard-blocked: KILL, unlimited
            approvals, eth_sign/blind hash, blocklist, drainer verdicts)

A mode never overrides a hard block and never touches a wallet that is not in the
vault (the operator's main seed stays offline).
"""
from __future__ import annotations

import datetime as dt
import re

from . import config, db
from .jsonio import Denied
from .log import get_logger

log = get_logger("policy")
MODES = ("safe", "balanced", "turbo")
MAX_WEI = 2 ** 256 - 1


def mode() -> str:
    m = (db.kv_get("mode") or config.env("AA_MODE", "balanced")).strip().lower()
    return m if m in MODES else "balanced"


def set_mode(m: str) -> str:
    m = m.lower()
    if m not in MODES:
        raise SystemExit(f"mode must be one of {MODES}")
    db.kv_set("mode", m)
    db.event("policy", f"mode -> {m}")
    return m


def cfg() -> dict:
    return config.policy()


def limits() -> dict:
    return cfg().get("limits", {}) or {}


def chain(name: str) -> dict:
    c = (cfg().get("chains") or {}).get(name)
    if not c:
        raise SystemExit(f"chain '{name}' not configured in policy.yaml")
    return c


def testnets() -> list[str]:
    return [n for n, c in (cfg().get("chains") or {}).items() if c.get("testnet")]


def is_testnet(name: str) -> bool:
    return bool(chain(name).get("testnet"))


def is_mainnet_chain_id(cid, default: bool = True) -> bool:
    """chain_id → mainnet? The single source is the `chains:` block in policy.yaml.

    An unknown chain is treated as MAINNET (fail-closed). sign.py used to hardcode a
    list of 6 entries, so Avalanche/Linea/zkSync/Mantle passed as testnet.
    """
    try:
        n = int(str(cid), 0) if not isinstance(cid, int) else cid
    except (TypeError, ValueError):
        return default
    if n <= 0:
        return default
    for _, c in (cfg().get("chains") or {}).items():
        try:
            if int((c or {}).get("chain_id") or 0) == n:
                return not bool(c.get("testnet"))
        except (TypeError, ValueError):
            continue
    return default


def decimals(name: str) -> int:
    return int(chain(name).get("native_decimals", 18))


def cap_for(name: str, kind: str) -> int:
    """Per-tx / daily / gas caps in base units, widened by the `turbo` block when relevant."""
    c = chain(name)
    if mode() == "turbo":
        over = (cfg().get("turbo") or {}).get("chains", {}).get(name) or {}
        c = {**c, **over}
    key = {"tx": "max_tx_native", "daily": "max_daily_native", "gas": "max_gas_native"}[kind]
    return int(float(c.get(key, 0)) * 10 ** decimals(name))


def check_value(name: str, wallet: str, value: int, gas_price: int = 0, gas: int = 0) -> None:
    d = 10 ** decimals(name)
    # Mainnet must be unlocked explicitly. The gate still applies (see needs_gate), but
    # this flag decides whether a mainnet transaction may exist at all — when it is
    # false, no path can get through.
    if not is_testnet(name) and not cfg().get("allow_mainnet", False):
        raise Denied(
            f"{name} is mainnet and allow_mainnet=false. Mainnet needs operator ACC: "
            f"set allow_mainnet: true in policy.yaml once the gate is approved."
        )
    if value > cap_for(name, "tx"):
        raise Denied(f"value {value/d:.6f} > per-tx cap {cap_for(name,'tx')/d:.6f} on {name}")
    gas_cost = gas_price * max(gas, 1)
    if gas_price and gas_cost > cap_for(name, "gas"):
        raise Denied(f"gas {gas_cost/d:.8f} > gas cap {cap_for(name,'gas')/d:.8f}")
    spent = db.spent_today(name, wallet)
    if spent + value > cap_for(name, "daily"):
        raise Denied(f"daily cap reached on {name}: {spent/d:.6f}+{value/d:.6f} > {cap_for(name,'daily')/d:.6f}")


def allowlisted_contract(name: str, address: str) -> bool:
    if not address:
        return False
    al = (cfg().get("contracts_allowlist") or {}).get(name) or []
    return address.lower() in {a.lower() for a in al}


def blocked(address: str) -> bool:
    return address.lower() in {a.lower() for a in (cfg().get("blocklist") or [])}


def domain_ok(domain: str) -> bool:
    d = domain.lower().removeprefix("www.")
    allowed = [a.lower() for a in (cfg().get("domain_allowlist") or [])]
    auto = config.HOME / "allowlist_domains.txt"
    if auto.exists():
        allowed += [ln.strip().lower() for ln in auto.read_text().splitlines() if ln.strip()]
    return any(d == a or d.endswith("." + a) for a in allowed)


def allowed_domains() -> list[str]:
    auto = config.HOME / "allowlist_domains.txt"
    extra = [ln.strip().lower() for ln in auto.read_text().splitlines() if ln.strip()] if auto.exists() else []
    return sorted({*(a.lower() for a in (cfg().get("domain_allowlist") or [])), *extra})


def disallow_domain(domain: str) -> bool:
    d = domain.lower().removeprefix("www.")
    f = config.HOME / "allowlist_domains.txt"
    hit = False
    if f.exists():
        keep = [ln for ln in f.read_text().splitlines() if ln.strip() and ln.strip().lower() != d]
        hit = len(keep) != len(f.read_text().splitlines())
        f.write_text("\n".join(keep) + ("\n" if keep else ""))
    y = cfg()
    items = y.get("domain_allowlist") or []
    if d in [i.lower() for i in items]:
        y["domain_allowlist"] = [i for i in items if i.lower() != d]
        config.save_yaml("policy.yaml", y)
        hit = True
    return hit


def origin_trusted(origin: str) -> bool:
    """Origin the operator already ACC'd (verdict warn) — do not gate it again."""
    f = config.HOME / "trusted_origins.txt"
    if not f.exists():
        return False
    d = origin.lower().removeprefix("www.")
    return d in {ln.strip().lower() for ln in f.read_text().splitlines() if ln.strip()}


def origin_trust(origin: str) -> None:
    f = config.HOME / "trusted_origins.txt"
    d = origin.lower().removeprefix("www.")
    cur = set(f.read_text().split()) if f.exists() else set()
    if d not in cur:
        with open(f, "a") as fh:
            fh.write(d + "\n")


def allow_domain(domain: str) -> None:
    d = domain.lower().removeprefix("www.")
    f = config.HOME / "allowlist_domains.txt"
    cur = set(f.read_text().split()) if f.exists() else set()
    if d not in cur:
        with open(f, "a") as fh:
            fh.write(d + "\n")


# ---------- gate scope (10 Des 2026) ----------
# mainnet (default) = gate only actions that touch mainnet
# semua    = legacy behaviour (connect + non-mainnet permits are gated too)
# mati     = zero gates; `safe` mode still wins
SCOPES = ("mainnet", "semua", "mati")
# F-06 (audit 14 Dec): "mati" = zero gates. `aa gate scope mati` from the CLI used to
# be enough, or anyone able to write .env (agent/LLM/tracker). It now needs an operator
# marker installed only over SSH: AA_GATE_OFF_ENABLE=1.
GATE_OFF_ENV = "AA_GATE_OFF_ENABLE"
_warned_scope_off = False


def _gate_off_allowed() -> bool:
    return (config.env(GATE_OFF_ENV, "") or "").strip() == "1"


def set_gate_scope(value: str | None = None) -> dict:
    """Read or write AA_GATE_SCOPE in ~/.airdrop-agent/.env (SSH emergency path)."""
    if value is None:
        return {"scope": gate_scope(), "allowed": list(SCOPES), "env": str(config.ENV_FILE)}
    v = value.strip().lower()
    if v not in SCOPES:
        raise SystemExit(f"unknown scope: {v} (choose {', '.join(SCOPES)})")
    if v == "mati" and not _gate_off_allowed():
        raise SystemExit(
            "scope 'mati' needs AA_GATE_OFF_ENABLE=1 in ~/.airdrop-agent/.env "
            "(operator, over SSH). The CLI/agent may not disable the gate on its own."
        )
    f = config.ENV_FILE
    lines = f.read_text().splitlines() if f.exists() else []
    out, hit = [], False
    for line in lines:
        if line.split("=", 1)[0].strip() == "AA_GATE_SCOPE":
            out.append(f"AA_GATE_SCOPE={v}")
            hit = True
        else:
            out.append(line)
    if not hit:
        out.append(f"AA_GATE_SCOPE={v}")
    f.write_text("\n".join(out) + "\n")
    import os
    os.environ["AA_GATE_SCOPE"] = v
    return {"scope": v, "allowed": list(SCOPES), "env": str(f)}


def gate_scope() -> str:
    v = (config.env("AA_GATE_SCOPE", "mainnet") or "").strip().lower()
    v = v if v in SCOPES else "mainnet"
    if v == "mati" and not _gate_off_allowed():
        # Fail-safe, not fail-dead: a .env written by another process must not
        # disable the gate AND must not make every needs_gate() blow up.
        global _warned_scope_off
        if not _warned_scope_off:
            _warned_scope_off = True
            import sys
            print("AA_GATE_SCOPE=mati ignored (needs AA_GATE_OFF_ENABLE=1) → mainnet",
                  file=sys.stderr)
        return "mainnet"
    return v


def _note_gate_off(action: str, kw: dict) -> None:
    """Audit trail each time scope `mati` skips a gate + a once-a-day notice.

    Every action is recorded even though some would not be gated under another
    scope — recomputing the full rule set per action is not worth it for one
    emergency switch.
    """
    try:
        db.event("gate_scope", f"scope mati: {action} passed without ACC", kw.get("identity_id"),
                 data={"chain": kw.get("chain"), "mainnet": bool(kw.get("mainnet"))}, level="warn")
    except Exception:  # noqa: BLE001 — the audit trail may not block the gate decision
        pass
    today = dt.date.today().isoformat()
    try:
        if db.kv_get("gate_off_notice") == today:
            return
        db.kv_set("gate_off_notice", today)
    except Exception:  # noqa: BLE001
        return
    try:
        from . import notify

        notify.send_owner("⚠️ AA_GATE_SCOPE=mati active — non-mainnet actions pass without a gate "
                          "(mainnet actions stay gated).")
    except Exception:  # noqa: BLE001
        pass


# ---------- ERC20 token cap (audit 16 Dec, P0 #1) ----------
# `check_value` only guards native value + gas; an ERC20 approve/transfer carries
# value_wei=0 so it never hit a cap. `max_tx_token`/`max_daily_token` in
# policy.yaml are WHOLE TOKEN units (default 1 / 10), not wei.
_DEC: dict[tuple[str, str], int] = {}


def token_decimals(name: str, token: str) -> int:
    """decimals() on-chain, cached per process. Fail-closed: without decimals no cap can be computed."""
    key = (name, token.lower())
    if key in _DEC:
        return _DEC[key]
    from eth_utils import to_checksum_address

    from . import chains

    try:
        w3, _ = chains.w3(name)
        out = w3.eth.call({"to": to_checksum_address(token), "data": "0x313ce567"})
        if len(out) < 32:
            raise ValueError("eth_call returned empty data — address is not an ERC20 contract")
        dec = int.from_bytes(out[:32], "big")
        if not 0 <= dec <= 36:
            raise ValueError(f"decimals {dec} outside 0..36")
    except Exception as e:  # noqa: BLE001
        raise Denied(f"decimals() of token {token} cannot be read on {name}: {str(e)[:120]}") from e
    _DEC[key] = dec
    return dec


def token_key(wallet: str, token: str) -> str:
    """Key of the `spend` row for a token (the spend table has no token column yet)."""
    return f"{wallet}#{token.lower()}"


def check_token_amount(name: str, token: str, amount: int, wallet: str) -> None:
    dec = token_decimals(name, token)
    c = chain(name)
    unit = 10 ** dec
    tx_cap = int(float(c.get("max_tx_token", 1)) * unit)
    day_cap = int(float(c.get("max_daily_token", 10)) * unit)
    if amount > tx_cap:
        raise Denied(f"token amount {amount / unit:g} > per-tx cap {tx_cap / unit:g} on {name} "
                     f"(raise max_tx_token in policy.yaml)")
    spent = db.spent_today(name, token_key(wallet, token))
    if spent + amount > day_cap:
        raise Denied(f"daily token cap reached on {name}: {spent / unit:g}+{amount / unit:g} > {day_cap / unit:g}")


# ---------- the single decision entrypoint ----------
def needs_gate(action: str, **kw) -> tuple[bool, list[str]]:
    """Return (gate_required, reasons). Callers create the gate and stop on True.

    Operator rule (applies to every mode): testnet within cap = IMMEDIATE.
    Mainnet = ALWAYS gate + operator ACC, no bypass path. That is why
    `allow_mainnet` (top-level or under turbo) can no longer switch the mainnet
    gate off — it only affects whether mainnet tx may run at all,
    not whether the gate is skipped.
    """
    m = mode()
    sc = gate_scope()
    if m == "safe":
        return True, ["safe mode"]
    # Mainnet actions are evaluated BEFORE scope `mati` (audit 16 Dec, P0 #4):
    # `AA_GATE_SCOPE=mati` used to return False first, so mainnet tx passed
    # without ACC — contradicting the docstring above.
    mainnet_reason = {"tx": "mainnet tx", "deploy": "deploy on mainnet",
                      "sign_typed": "permit/order mainnet"}.get(action)
    if mainnet_reason and kw.get("mainnet"):
        return True, [mainnet_reason]
    if sc == "mati":
        _note_gate_off(action, kw)
        return False, []
    if m == "turbo":
        if action in ("connect", "sign_text", "quest", "follow", "chat", "checkin", "deploy"):
            if action == "deploy" and not is_testnet(kw.get("chain", "sepolia")):
                return True, ["deploy on mainnet"]
            return False, []
        if action == "sign_typed":
            if kw.get("risky") and (kw.get("mainnet") or not (cfg().get("turbo") or {}).get("allow_permits", False)):
                return True, ["risky typed data (permit/order)"]
            return False, []
        if action == "tx":
            # Mainnet is ALWAYS gated — the allow_mainnet flag may not bypass it.
            if kw.get("mainnet"):
                return True, ["mainnet tx"]
            if not kw.get("contract_ok", True):
                return True, ["contract not allowlisted"]
            return False, []
        return False, []

    # balanced
    if action == "tx":
        if kw.get("mainnet"):
            return True, ["mainnet tx"]
        if not kw.get("contract_ok", True):
            return True, ["contract not allowlisted"]
        return False, []
    if action == "sign_typed":
        # mainnet is already handled above (always gated).
        if sc == "semua" and kw.get("risky"):
            return True, ["permit/order typed data"]
        return False, []
    if action == "connect":
        if sc != "semua":
            return False, []
        return not kw.get("safe_origin", False), ["origin not allowlisted / scam_check not ok"]
    if action == "deploy":
        return bool(kw.get("mainnet")), ["deploy on mainnet"]
    return False, []


def action_budget(kind: str) -> int:
    """How many of an action per hour the mode allows (0 = unlimited)."""
    base = {"follow": 40, "chat": 60, "connect": 30, "tx": 20, "quest": 12}.get(kind, 60)
    mult = {"safe": 0.5, "balanced": 1, "turbo": 2}.get(mode(), 1)
    return int(base * mult)


def actions_last_hour(kind: str) -> int:
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1)).isoformat(timespec="seconds")
    return int(db.scalar("SELECT COUNT(*) FROM events WHERE kind=? AND ts>=?", (kind, since), 0) or 0)


def within_budget(kind: str) -> bool:
    b = action_budget(kind)
    return b == 0 or actions_last_hour(kind) < b


def note(kind: str, msg: str, identity_id: str | None = None, data: dict | None = None) -> None:
    db.event(kind, msg, identity_id, data=data)


UINT_RE = re.compile(r"^\d+$")


def unlimited_approval(amount: str | int | None) -> bool:
    if amount is None:
        return False
    try:
        return int(amount) >= MAX_WEI - 1
    except (TypeError, ValueError):
        return False
