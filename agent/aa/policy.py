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
    """chain_id → mainnet? Sumber tunggal = blok `chains:` policy.yaml.

    Chain tak dikenal diperlakukan MAINNET (fail-closed). Dulu daftar hardcode
    6 entri di sign.py, jadi Avalanche/Linea/zkSync/Mantle lolos sebagai testnet.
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
    # Mainnet harus dibuka eksplisit. Gate tetap wajib (lihat needs_gate), tapi
    # flag ini yang menentukan apakah transaksi mainnet boleh ada sama sekali —
    # kalau false, tidak ada jalur yang bisa melewatinya.
    if not is_testnet(name) and not cfg().get("allow_mainnet", False):
        raise Denied(
            f"{name} adalah mainnet dan allow_mainnet=false. Mainnet butuh ACC operator: "
            f"set allow_mainnet: true di policy.yaml setelah gate disetujui."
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
    """Origin yang sudah pernah di-ACC operator (verdict warn) — jangan gate lagi."""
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
# mainnet (default) = gate hanya aksi yang menyentuh mainnet
# semua   = perilaku lama (connect + permit non-mainnet ikut di-gate)
# mati    = nol gate; mode `safe` tetap menang
SCOPES = ("mainnet", "semua", "mati")
# F-06 (audit 14 Des): "mati" = nol gate. Dulu cukup `aa gate scope mati` dari CLI
# atau siapa pun yang bisa menulis .env (agent/LLM/tracker). Sekarang butuh penanda
# operator yang hanya dipasang lewat SSH: AA_GATE_OFF_ENABLE=1.
GATE_OFF_ENV = "AA_GATE_OFF_ENABLE"
_warned_scope_off = False


def _gate_off_allowed() -> bool:
    return (config.env(GATE_OFF_ENV, "") or "").strip() == "1"


def set_gate_scope(value: str | None = None) -> dict:
    """Baca atau tulis AA_GATE_SCOPE di ~/.airdrop-agent/.env (jalur darurat SSH)."""
    if value is None:
        return {"scope": gate_scope(), "allowed": list(SCOPES), "env": str(config.ENV_FILE)}
    v = value.strip().lower()
    if v not in SCOPES:
        raise SystemExit(f"scope tidak dikenal: {v} (pilih {', '.join(SCOPES)})")
    if v == "mati" and not _gate_off_allowed():
        raise SystemExit(
            "scope 'mati' butuh AA_GATE_OFF_ENABLE=1 di ~/.airdrop-agent/.env "
            "(operator, lewat SSH). CLI/agent tidak boleh mematikan gate sendiri."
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
        # Fail-safe, bukan fail-dead: .env yang ditulis proses lain tidak boleh
        # mematikan gate DAN tidak boleh membuat setiap needs_gate() meledak.
        global _warned_scope_off
        if not _warned_scope_off:
            _warned_scope_off = True
            import sys
            print("AA_GATE_SCOPE=mati diabaikan (butuh AA_GATE_OFF_ENABLE=1) → mainnet",
                  file=sys.stderr)
        return "mainnet"
    return v


def _note_gate_off(action: str, kw: dict) -> None:
    """Jejak audit tiap kali scope `mati` melewatkan gate + notice sekali sehari.

    Semua aksi dicatat walau sebagian tidak akan di-gate di scope lain — menghitung
    ulang aturan penuh per aksi tidak sepadan untuk satu saklar darurat.
    """
    try:
        db.event("gate_scope", f"scope mati: {action} lolos tanpa ACC", kw.get("identity_id"),
                 data={"chain": kw.get("chain"), "mainnet": bool(kw.get("mainnet"))}, level="warn")
    except Exception:  # noqa: BLE001 — jejak audit tidak boleh memblokir keputusan gate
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

        notify.send_owner("⚠️ AA_GATE_SCOPE=mati aktif — aksi non-mainnet lolos tanpa gate "
                          "(aksi mainnet tetap di-gate).")
    except Exception:  # noqa: BLE001
        pass


# ---------- cap token ERC20 (audit 16 Des, P0 #1) ----------
# `check_value` hanya menjaga value native + gas; approve/transfer ERC20 punya
# value_wei=0 sehingga tidak pernah kena cap. `max_tx_token`/`max_daily_token`
# di policy.yaml = satuan TOKEN PENUH (default 1 / 10), bukan wei.
_DEC: dict[tuple[str, str], int] = {}


def token_decimals(name: str, token: str) -> int:
    """decimals() on-chain, cache per proses. Fail-closed: tanpa decimals cap tidak bisa dihitung."""
    key = (name, token.lower())
    if key in _DEC:
        return _DEC[key]
    from eth_utils import to_checksum_address

    from . import chains

    try:
        w3, _ = chains.w3(name)
        out = w3.eth.call({"to": to_checksum_address(token), "data": "0x313ce567"})
        if len(out) < 32:
            raise ValueError("eth_call balas data kosong — alamat bukan kontrak ERC20")
        dec = int.from_bytes(out[:32], "big")
        if not 0 <= dec <= 36:
            raise ValueError(f"decimals {dec} di luar 0..36")
    except Exception as e:  # noqa: BLE001
        raise Denied(f"decimals() token {token} tidak bisa dibaca di {name}: {str(e)[:120]}") from e
    _DEC[key] = dec
    return dec


def token_key(wallet: str, token: str) -> str:
    """Kunci baris `spend` untuk token (tabel spend belum punya kolom token)."""
    return f"{wallet}#{token.lower()}"


def check_token_amount(name: str, token: str, amount: int, wallet: str) -> None:
    dec = token_decimals(name, token)
    c = chain(name)
    unit = 10 ** dec
    tx_cap = int(float(c.get("max_tx_token", 1)) * unit)
    day_cap = int(float(c.get("max_daily_token", 10)) * unit)
    if amount > tx_cap:
        raise Denied(f"token amount {amount / unit:g} > per-tx cap {tx_cap / unit:g} on {name} "
                     f"(naikkan max_tx_token di policy.yaml)")
    spent = db.spent_today(name, token_key(wallet, token))
    if spent + amount > day_cap:
        raise Denied(f"daily token cap reached on {name}: {spent / unit:g}+{amount / unit:g} > {day_cap / unit:g}")


# ---------- the single decision entrypoint ----------
def needs_gate(action: str, **kw) -> tuple[bool, list[str]]:
    """Return (gate_required, reasons). Callers create the gate and stop on True.

    Aturan operator (berlaku semua mode): testnet di dalam cap = LANGSUNG.
    Mainnet = SELALU gate + ACC operator, tanpa jalur bypass. Karena itu
    `allow_mainnet` (top-level maupun turbo) tidak lagi bisa mematikan gate
    mainnet — nilainya hanya memengaruhi apakah tx mainnet boleh jalan sama
    sekali, bukan apakah gate dilewati.
    """
    m = mode()
    sc = gate_scope()
    if m == "safe":
        return True, ["safe mode"]
    # Aksi mainnet dievaluasi SEBELUM scope `mati` (audit 16 Des, P0 #4): dulu
    # `AA_GATE_SCOPE=mati` mengembalikan False lebih dulu, jadi tx mainnet lolos
    # tanpa ACC — bertentangan dengan docstring di atas.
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
            # Mainnet SELALU gate — flag allow_mainnet tidak boleh melewatinya.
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
        # mainnet sudah ditangani di atas (selalu gate).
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
