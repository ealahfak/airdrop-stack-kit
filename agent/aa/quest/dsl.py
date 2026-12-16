"""Quest DSL: declare a garapan once, run it forever.

Shape (YAML file in ~/.airdrop-agent/quests or inline in the DB):

  id: my-project           # slug, unique
  name: My Project
  url: https://app.example.com/tasks
  platform: generic        # galxe | zealy | layer3 | questn | intract | generic
  chain: base-sepolia
  daily: true              # re-arm every day for points
  cooldown_hours: 24
  steps:
    - goto: https://app.example.com/tasks
    - dismiss: true
    - wallet: connect
    - switch: base-sepolia
    - click: "Claim points"
    - assert_text: "Claimed"
    - screenshot: claimed

Step vocabulary is validated here so a typo fails before a browser opens.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
from pathlib import Path

import yaml

from .. import config, db
from ..jsonio import Denied

PLATFORMS = ("generic", "galxe", "zealy", "layer3", "questn", "intract", "custom")
# Steps the LLM may not author: eval/api bypass the origin, the rest move funds.
LLM_FORBIDDEN = {"eval", "api", "upload", "sign", "tx", "deploy"}

STEP_KEYS = {
    "goto": str, "click": str, "click_optional": str, "fill": dict, "form": dict,
    "wallet": (str, dict), "switch": str,
    "follow": str, "like": str, "retweet": str, "post": str, "join": str, "react": str,
    "type": dict, "press": str, "select": dict, "scroll": int, "wait": (int, float),
    "assert_text": str, "screenshot": str, "eval": str, "faucet": dict, "tx": dict,
    "deploy": dict, "checkin": str, "manual": str, "dismiss": bool,
    # Overlay/consent primitives. `dismiss` only closes cookies; real sites also have
    # Terms of use and login modals covering the buttons — without these primitives a template
    # must write its own `eval` and often misses the target.
    "accept_terms": (bool, str, dict), "dismiss_overlays": bool, "click_topmost": str, "upload": dict,
    "sleep_rand": list, "sign": dict, "api": dict, "if_text": dict, "back": bool,
}
from . import step_loader  # noqa: E402  (fungsional: daftarkan custom step)


REQUIRED = {"id", "url", "steps"}
# Outcome contract. `verify: none` = proof is the tx receipt, not the page.
# `verify: {selector: css}` / `{js: expr}` = the template points at the real signal
# instead of hoping a generic word appears.
# `verify: proof` = the work happens off-page (SDK/HTTP); a custom step
# that declares `verified` once its on-chain proof is confirmed.
VERIFY_MODES = ("auto", "none", "tx", "proof")
# Top-level keys the runner actually reads. Anything else is a typo that would
# silently do nothing (a misspelled `maxfail` never blocked a quest).
KNOWN_KEYS = REQUIRED | {
    "name", "platform", "chain", "cooldown_hours", "max_fail", "daily", "gate",
    "verify", "done_markers", "blocked_markers", "project", "score", "notes", "tags",
    # pacing: how hard to try before calling a step failed
    "step_attempts", "step_timeout", "backoff",
    # LLM recovery (opt-in): the button label changed → the LLM picks from the DOM candidates.
    # Only for click steps; never wallet/sign/tx.
    "allow_llm_retry",
    # per-quest browser engine: "camoufox" (Firefox stealth, no wallet extension)
    "engine",
    # per-card budget (RANCANGAN-budget-fleksibel): a token cap that adapts to the template
    "budget",
    # pages whose compositor is pegged → the final screenshot always times out
    # (CITIZENS 9 Dec). Skip the ad.after screenshot; proof = verify + proof_mode=text.
    "no_screenshot",
}


def path_for(qid: str) -> Path:
    return config.QUEST_DIR / f"{qid}.yaml"


def validate(q: dict) -> list[str]:
    errs = []
    for k in REQUIRED:
        if k not in q:
            errs.append(f"missing required key: {k}")
    if not q.get("url"):
        errs.append("url is required")
    elif not str(q["url"]).startswith(("http://", "https://")):
        errs.append("url must start with http(s)://")
    if q.get("platform") and q["platform"] not in PLATFORMS:
        errs.append(f"platform must be one of {PLATFORMS}")
    if q.get("chain"):
        from .. import policy

        # `auto` is resolved at run time (chain_map per origin); do not reject it during validation.
        if q["chain"] != "auto" and q["chain"] not in (policy.cfg().get("chains") or {}):
            errs.append(f"chain {q['chain']} not in policy.yaml")
    if q.get("verify") is not None:
        v = q["verify"]
        if isinstance(v, dict):
            if not (v.get("selector") or v.get("js")):
                errs.append("verify mapping needs 'selector' or 'js'")
            elif v.get("selector") is not None and not isinstance(v["selector"], str):
                errs.append("verify.selector must be a string")
            elif v.get("js") is not None and not isinstance(v["js"], str):
                errs.append("verify.js must be a string")
            unknown_v = set(v) - {"selector", "js", "timeout"}
            if unknown_v:
                errs.append(f"verify: unknown keys {sorted(unknown_v)}")
        elif str(v).lower() not in VERIFY_MODES:
            errs.append(f"verify must be one of {VERIFY_MODES} or a selector/js mapping")
    for key in ("done_markers", "blocked_markers"):
        if q.get(key) is not None and not isinstance(q[key], list):
            errs.append(f"{key} must be a list of strings")
    if q.get("max_fail") is not None and not isinstance(q["max_fail"], int):
        errs.append("max_fail must be an integer")
    if q.get("budget") is not None:
        b = q["budget"]
        if not isinstance(b, dict):
            errs.append("budget must be a mapping")
        else:
            unknown_b = set(b) - {"token", "approve_max"}
            if unknown_b:
                errs.append(f"budget: unknown keys {sorted(unknown_b)}")
            tok = b.get("token")
            if tok is not None and not (isinstance(tok, str) and tok.startswith("0x") and len(tok) == 42):
                errs.append("budget.token must be a 0x address")
            am = b.get("approve_max", "auto")
            if not (str(am).lower() == "auto"
                    or (isinstance(am, (int, float)) and not isinstance(am, bool) and am >= 0)):
                errs.append("budget.approve_max must be 'auto' or a number ≥ 0")
    unknown = set(q) - KNOWN_KEYS - {"_status", "_runs"}
    if unknown:
        errs.append(f"unknown keys: {sorted(unknown)}")
    steps = q.get("steps") or []
    if not isinstance(steps, list) or not steps:
        errs.append("steps must be a non-empty list")
    for i, st in enumerate(steps if isinstance(steps, list) else []):
        if not isinstance(st, dict) or len(st) != 1:
            errs.append(f"step {i}: must be a mapping with exactly one action")
            continue
        key, val = next(iter(st.items()))
        if key not in STEP_KEYS and key not in step_loader.known():
            errs.append(f"step {i}: unknown action '{key}' (known: {', '.join(sorted(STEP_KEYS))} + custom)")
        elif key in STEP_KEYS and not isinstance(val, STEP_KEYS[key]):
            errs.append(f"step {i}: '{key}' expects {STEP_KEYS[key]}")
    return errs


def import_file(path: Path, *, status: str = "pending", source: str = "file") -> dict:
    q = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    if q.get("id") and db.one("SELECT 1 FROM quests WHERE id=?", (q["id"],)):
        raise Denied(f"quest exists: {q['id']} (remove it first)")
    errs = validate(q)
    if errs:
        raise Denied("invalid quest: " + "; ".join(errs))
    q["id"] = str(q["id"])
    save(q, status=status, source=source, raw=Path(path).read_text(encoding="utf-8"))
    return {"id": q["id"], "name": q.get("name"), "steps": len(q["steps"]), "status": status}


def save(q: dict, *, status: str = "pending", source: str = "cli", raw: str | None = None,
         cooldown_hours: int | None = None) -> None:
    if cooldown_hours is not None:
        q["cooldown_hours"] = cooldown_hours
    body = raw or yaml.safe_dump(q, sort_keys=False, allow_unicode=True)
    now = db.now()
    db.execute(
        "INSERT INTO quests(id,project,platform,url,chain,status,score,source,yaml,meta,created_at,updated_at)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)"
        " ON CONFLICT(id) DO UPDATE SET url=excluded.url, chain=excluded.chain, yaml=excluded.yaml,"
        " status=excluded.status, updated_at=excluded.updated_at",
        (q["id"], q.get("project") or q.get("name") or q["id"], q.get("platform", "generic"), q.get("url"),
         q.get("chain", ""), status, int(q.get("score") or 0), source, body,
         json.dumps({k: v for k, v in q.items() if k not in ("steps",)}, default=str), now, now))


def load(qid: str) -> dict:
    r = db.one("SELECT * FROM quests WHERE id=? OR project=?", (qid, qid))
    if not r:
        raise Denied(f"quest not found: {qid}")
    q = yaml.safe_load(r["yaml"])
    q["_status"] = r["status"]
    q["_runs"] = int(db.scalar("SELECT COUNT(*) FROM runs WHERE quest_id=?", (qid,), 0) or 0)
    return q


def listing(status: str | None = None) -> list[dict]:
    q = "SELECT id,project,platform,url,chain,status,score,source,updated_at FROM quests"
    args: tuple = ()
    if status:
        q += " WHERE status=?"
        args = (status,)
    return db.rows(q + " ORDER BY score DESC, id", args)


def remove(qid: str) -> dict:
    db.execute("DELETE FROM quests WHERE id=?", (qid,))
    p = path_for(qid)
    if p.exists():
        p.unlink()
    return {"deleted": qid}


def set_status(qid: str, status: str) -> None:
    db.execute("UPDATE quests SET status=?, updated_at=? WHERE id=?", (status, db.now(), qid))


def due(q: dict) -> bool:
    if q.get("_status") in ("done", "skipped"):
        return False
    last = db.one("SELECT started_at,status FROM runs WHERE quest_id=? ORDER BY id DESC", (q.get("id"),))
    if not last:
        return True
    if q.get("daily") and db.checked_in_today(q["id"]):
        return False
    hrs = float(q.get("cooldown_hours") or (20 if q.get("daily") else 0))
    # A blocked quest is parked, not dead. The usual cause is a manual step the
    # operator has since finished, or a gate they have since approved — retrying
    # after the cooldown is what lets the queue recover on its own instead of
    # needing someone to remember it exists. A template that keeps failing still
    # parks itself again on the next run, so this cannot loop forever.
    if q.get("_status") == "blocked":
        hrs = hrs or 6
    if not last["started_at"] or not hrs:
        return True
    try:
        t = dt.datetime.fromisoformat(last["started_at"])
    except ValueError:
        return True
    # Rows written before timestamps carried an offset (and any row inserted by a
    # caller that passed a naive ISO string) come back naive. Comparing those
    # against an aware "now" raises TypeError, which would take down the whole
    # queue scan instead of just skipping one quest — so assume UTC and move on.
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    return (dt.datetime.now(dt.timezone.utc) - t) > dt.timedelta(hours=hrs)


def next_due(limit: int = 5) -> list[dict]:
    """Quests ready to run now, pending first then retryable blocked ones.

    `blocked` is included because most blocks are a manual step the operator has
    since finished or a gate they have since approved; excluding it meant those
    quests never ran again unless someone reset them by hand.
    """
    out = []
    for status in ("pending", "blocked"):
        for r in listing(status):
            q = load(r["id"])
            q["_status"] = r["status"]
            if due(q):
                out.append(q)
            if len(out) >= limit:
                return out
    return out


def scaffold(name: str, url: str, platform: str = "generic", chain: str = "") -> dict:
    qid = config.slug(name)
    q = {"id": qid, "name": name, "url": url, "platform": platform, "chain": chain,
         "daily": False, "steps": [
             {"goto": url},
             {"dismiss": True},
             {"wallet": "connect"},
             {"screenshot": "start"},
             {"manual": "describe the remaining manual steps"},
         ]}
    return q


def steps_from_probe(probe: dict, platform: str = "generic") -> tuple[list, list[str]]:
    """T6: generate quest steps from a page snapshot via LLM (opt-in --gen).

    Returns (steps, warnings). warnings non-empty → caller may fall back to scaffold.
    No LLM / parse failure / zero valid steps → scaffold (never hard-fail).
    """
    from .. import humanize

    if not humanize.llm_available() or not humanize.func_on("dsl"):
        return [], ["LLM not available — using scaffold"]
    title = (probe.get("title") or "")[:120]
    fields = probe.get("fields") or []
    text = (probe.get("text") or "")[:1500]
    field_bul = "\n".join(f"- {f}" for f in fields[:25]) or "- (no fields detected)"
    prompt = (
        "Write airdrop quest steps for an automator. Page:\n"
        f"URL: {probe.get('url') or ''}\nTitle: {title}\nForm fields:\n{field_bul}\n"
        f"Text fragment:\n{text[:800]}\n\n"
        "Task: write the list of steps (YAML list) that completes this quest. Allowed verbs:\n"
        "goto, dismiss, accept_terms, dismiss_overlays, click, click_optional, fill, form, "
        "wallet, switch, type, press, select, scroll, wait, sleep_rand, assert_text, screenshot, "
        "checkin, manual.\n"
        "Rules: start with goto; use click with the button label text (not a bloated selector); "
        "wallet: connect if there is a connect wallet; end with screenshot or assert_text "
        "if there is a completion marker; steps needing a human → manual. Answer with the YAML list only, "
        "no markdown fence, no explanation."
    )
    out = humanize.llm(prompt, system=("You write quest YAML steps for an airdrop automator. "
                                       "Reply with the steps list only."),
                       max_tokens=1800, temperature=0.2)
    if not out:
        return [], ["LLM did not answer — using scaffold"]
    try:
        y = yaml.safe_load(out)
    except Exception as e:  # noqa: BLE001
        return [], [f"LLM YAML parse failed ({type(e).__name__}) — using scaffold"]
    steps = y if isinstance(y, list) else (y.get("steps") if isinstance(y, dict) else None)
    if not isinstance(steps, list):
        return [], ["LLM output is not a step list — using scaffold"]
    valid = []
    for raw in steps:
        if not isinstance(raw, dict):
            continue
        # Format A: {goto: url} (1 key). Format B: {step: goto, url: ...} (LLM verbose) → normalisasi.
        if "step" in raw and isinstance(raw.get("step"), str):
            key = str(raw["step"])
            sub = {k: v for k, v in raw.items() if k != "step"}
            if not sub:
                raw = {key: True}
            else:
                raw = {key: sub}
        if len(raw) != 1:
            continue
        key, val = next(iter(raw.items()))
        # prompt kadang kasih {click: {text: "..."}} → flatten ke teks
        if isinstance(val, dict) and len(val) == 1 and key in ("click", "click_optional", "goto", "screenshot", "assert_text"):
            val = next(iter(val.values()))
        if key in LLM_FORBIDDEN:
            continue
        if key in STEP_KEYS and isinstance(val, STEP_KEYS[key]):
            valid.append({key: val})
    if not valid:
        return [], ["LLM produced no valid steps — using scaffold"]
    # keep the structure always runnable: sort the goto steps to the front
    non_goto = [s for s in valid if next(iter(s)) != "goto"]
    gotos = [s for s in valid if next(iter(s)) == "goto"]
    final = (gotos or [{"goto": probe.get("url") or ""}]) + non_goto
    return final, []


def write_file(q: dict) -> Path:
    p = path_for(q["id"])
    p.write_text(yaml.safe_dump(q, sort_keys=False, allow_unicode=True))
    return p


def fingerprint(q: dict) -> str:
    return hashlib.sha256(json.dumps(q, sort_keys=True, default=str).encode()).hexdigest()[:16]
