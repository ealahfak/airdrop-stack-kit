"""Approval gates: a human code, bound to the exact payload hash.

The code is delivered only through the operator's Telegram bot. Reusing an approved
gate requires an identical payload — a changed recipient/amount/domain is a new gate.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets

from . import config, db, notify, policy
from .jsonio import Denied, Gate
from .log import get_logger

log = get_logger("gates")


def _hash(payload: dict) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


def with_data(payload: dict, data: str) -> dict:
    """Gate payload carrying the FULL calldata plus length/hash trace.

    Callers used to truncate `data[:4000]` before `_hash`, so two transactions
    identical in their first 4000 characters hashed the same and one approval
    covered both (audit 16 Dec, P0 #2). Only the summary text is truncated.
    """
    return {**payload, "data": data, "data_len": len(data),
            "data_sha256": hashlib.sha256(data.encode()).hexdigest()[:16]}


def _ttl() -> int:
    return int(policy.limits().get("gate_ttl_minutes", 720))


def pending_for(payload: dict) -> dict | None:
    # 'undelivered' counts as existing too: otherwise every retry creates a new gate
    # and the table fills with dead gates nobody can approve.
    return db.one("SELECT * FROM gates WHERE payload_hash=? AND status IN ('pending','undelivered')"
                  " ORDER BY id DESC", (_hash(payload),))


def create(kind: str, summary: str, payload: dict) -> int:
    existing = pending_for(payload)
    if existing:
        return int(existing["id"])
    code = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(6))
    gid = db.execute(
        "INSERT INTO gates(kind,summary,payload,payload_hash,code_hash,created_at)"
        " VALUES(?,?,?,?,?,?)",
        (kind, summary, json.dumps(payload, default=str), _hash(payload),
         hashlib.sha256(code.encode()).hexdigest(), db.now()))
    db.event("gate", f"#{gid} {kind}: {summary[:160]}", payload.get("identity_id"), level="warn")
    # The gate code is a credential. DM the owner only; forum groups hold other members.
    delivered = notify.send_owner(notify.gate_message(gid, kind, summary, code), silent=False)
    if not delivered:
        # Two very different cases — do not conflate them:
        #
        # 1. Owner NOT configured (dev/CI/local shell). send_owner prints the code to
        #    stderr — the operator running the command still sees it, so this gate can
        #    still be approved. Status stays 'pending'.
        # 2. Owner EXISTS but delivery failed (bot down, wrong token, network). The code
        #    truly reached nobody -> the gate is dead until the TTL runs out.
        #    Mark it 'undelivered' so `aa gate list` warns and
        #    `aa gate resend` can mint a fresh code.
        if notify.owner_id():
            db.execute("UPDATE gates SET status='undelivered' WHERE id=?", (gid,))
            db.event("gate", f"#{gid} code FAILED to reach owner (check TG_OWNER_USER_ID)",
                     level="error")
            log.error("gate #%s created WITHOUT a delivered code — run `aa gate resend %s`", gid, gid)
        else:
            db.event("gate", f"#{gid} owner not configured yet — code printed to stderr",
                     level="warn")
    return gid


def resend(gid: int) -> dict:
    """Resend the code of a gate that was never delivered / never decided.

    The old code cannot be recovered (only its sha256 is stored), so a NEW code
    is minted and code_hash is overwritten. Safe because the gate was never used:
    status pending/undelivered means nobody has approved anything.
    """
    row = db.one("SELECT * FROM gates WHERE id=?", (gid,))
    if not row:
        raise SystemExit(f"gate #{gid} does not exist")
    if row["status"] not in ("pending", "undelivered"):
        raise SystemExit(f"gate #{gid} has status '{row['status']}' — only pending/undelivered "
                         f"can be resent")
    code = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(6))
    db.execute("UPDATE gates SET code_hash=?, status='pending' WHERE id=?",
               (hashlib.sha256(code.encode()).hexdigest(), gid))
    payload = json.loads(row["payload"] or "{}")
    ok = notify.send_owner(notify.gate_message(gid, row["kind"], row["summary"], code), silent=False)
    if ok:
        db.event("gate", f"#{gid} kode dikirim ulang ke owner")
    else:
        db.execute("UPDATE gates SET status='undelivered' WHERE id=?", (gid,))
        db.event("gate", f"#{gid} code FAILED on resend", level="error")
    return {"gate": gid, "delivered": ok, "status": "pending" if ok else "undelivered",
            "identity_id": payload.get("identity_id")}


def require(kind: str, summary: str, payload: dict) -> None:
    """Gate unless an identical approved payload is still fresh, else raise Gate."""
    p = {**payload, "_kind": kind} if not payload.get("_kind") else payload
    h = _hash(p)
    with db.db() as con:
        r = con.execute("SELECT * FROM gates WHERE payload_hash=? AND status='approved' ORDER BY id DESC", (h,)).fetchone()
        if r:
            con.execute("UPDATE gates SET status='used', decided_at=? WHERE id=?", (db.now(), r["id"]))
            return
    gid = create(kind, summary, p)
    raise Gate(f"approval #{gid} required — {summary} | approve: aa gate approve {gid} <code> "
               f"(or allow the domain first: aa allow add <domain>)")


def _check_code(gid: int, code: str) -> dict:
    r = db.one("SELECT * FROM gates WHERE id=?", (gid,))
    if not r:
        raise Denied(f"gate #{gid} not found")
    if r["status"] != "pending":
        raise Denied(f"gate #{gid} already {r['status']}")
    given = code.strip().upper()
    # Hash-only: the plaintext code is never stored (the `code` column was migrated out).
    ok = hmac.compare_digest(hashlib.sha256(given.encode()).hexdigest(), r["code_hash"] or "")
    if not ok:
        raise Denied(f"wrong code for gate #{gid}")
    return r


def approve(gid: int, code: str) -> dict:
    r = _check_code(gid, code)
    db.execute("UPDATE gates SET status='approved', decided_at=? WHERE id=?", (db.now(), gid))
    db.event("gate", f"#{gid} approved", level="info")
    try:
        payload = json.loads(r["payload"] or "{}")
    except ValueError:
        payload = {}
    if payload.get("domain"):
        policy.allow_domain(payload["domain"])
    if payload.get("quest_yaml"):
        db.execute("UPDATE quests SET status='pending', updated_at=? WHERE id=?", (db.now(), payload["quest_id"]))
    return {"gate": gid, "status": "approved", "kind": r["kind"]}


def reject(gid: int, reason: str = "") -> dict:
    db.execute("UPDATE gates SET status='rejected', decided_at=? WHERE id=?", (db.now(), gid))
    if reason:
        db.execute("UPDATE gates SET summary=summary||? WHERE id=?", (f" (reject: {reason})", gid))
    db.event("gate", f"#{gid} rejected {reason}")
    return {"gate": gid, "status": "rejected"}


def consume(payload: dict) -> dict | None:
    candidates = [payload]
    if not payload.get("_kind"):
        candidates.append({**payload, "_kind": "tx"})
    with db.db() as con:
        r = None
        for p in candidates:
            r = con.execute("SELECT id,created_at FROM gates WHERE payload_hash=? AND status='approved'"
                            " ORDER BY id DESC", (_hash(p),)).fetchone()
            if r and _age_min(r["created_at"]) <= _ttl():
                break
            r = None
        if not r:
            return None
        con.execute("UPDATE gates SET status='used' WHERE id=?", (r["id"],))
        return {"gate": r["id"]}


def list_gates(status: str = "pending") -> list[dict]:
    # 'undelivered' = a gate whose code never arrived; if it were hidden from the pending
    # list the operator would have no way to see which gate needs `aa gate resend`.
    want = ("pending", "undelivered") if status == "pending" else (status,)
    q = "SELECT id,kind,summary,status,created_at FROM gates WHERE status IN (%s) ORDER BY id DESC LIMIT 50" % (
        ",".join("?" * len(want)),)
    out = db.rows(q, want)
    for g in out:
        age = _age_min(g["created_at"])
        g["age_min"] = age
        g["expired"] = age > _ttl()
        g["needs_resend"] = g["status"] == "undelivered"
    return out


def get_gate(gid: int) -> dict:
    """Return one full gate + payload. The tracker bot uses it to map
    approve → origin → resume the related needs_operator card."""
    q = "SELECT * FROM gates WHERE id=?"
    r = db.one(q, (gid,))
    if not r:
        raise Denied(f"gate #{gid} not found")
    out = dict(r)
    try:
        out["payload"] = json.loads(out.get("payload") or "{}")
    except (TypeError, ValueError):
        out["payload"] = {}
    return out


def _age_min(ts: str) -> int:
    import datetime as dt

    try:
        t = dt.datetime.fromisoformat(ts)
    except ValueError:
        return 0
    return int((dt.datetime.now(dt.timezone.utc) - t).total_seconds() / 60)


def expire_old() -> int:
    cutoff = _ttl()
    n = 0
    for g in db.rows("SELECT id FROM gates WHERE status='pending'"):
        if _age_min(db.one("SELECT created_at FROM gates WHERE id=?", (g["id"],))["created_at"]) > cutoff:
            db.execute("UPDATE gates SET status='expired' WHERE id=?", (g["id"],))
            n += 1
    return n


TRACKER_ENV = "./.env.local"
# The tracker unit name may differ per installation; override it with AA_TRACKER_UNIT.
TRACKER_UNIT = config.env("AA_TRACKER_UNIT", "airdrop-tracker")


def _refuse_if_shared_poller(token: str) -> None:
    """Two getUpdates on the same token = updates stolen from each other (offsets collide).

    The tracker bot holds the long-poll on this token. If its service is up and uses
    the same token, polling here is FORBIDDEN — operator commands are read there.
    Deliberate override: AA_ALLOW_SHARED_POLL=1 (only after the tracker bot is stopped).
    """
    if config.env("AA_ALLOW_SHARED_POLL") == "1":
        return
    try:
        env_txt = open(TRACKER_ENV, encoding="utf-8").read()
    except OSError:
        return
    other = ""
    for line in env_txt.splitlines():
        if line.startswith("TELEGRAM_BOT_TOKEN="):
            other = line.split("=", 1)[1].strip().strip('"').strip("'")
            break
    if not other or other != token:
        return
    import subprocess

    r = subprocess.run(["systemctl", "--user", "is-active", TRACKER_UNIT],
                       capture_output=True, text=True)
    if r.stdout.strip() == "active":
        raise Denied(
            f"gate poll REFUSED: tracker bot ({TRACKER_UNIT}) is active on the same "
            "token and already holds the long-poll. Two pollers = updates stolen from each "
            "other. approve/stop commands are read by the tracker bot — send them there. "
            "To force it: stop the service "
            "then set AA_ALLOW_SHARED_POLL=1.")


def poll_telegram() -> dict:
    """Ingest `approve <id> <CODE>` / `reject <id>` / `mode ...` / `stop` / `go` from the owner only.

    Honest by construction: when Telegram answers `ok:false` (including 409 Conflict from
    another process's long-poll), this function RAISES — it never returns `updated:{}` that
    reads "healthy" while blind. The watchdog cron relies on the exit code, not the message.
    """
    token, owner = config.env("TG_REPORT_BOT_TOKEN"), config.env("TG_OWNER_USER_ID")
    if not (token and owner):
        return {"updated": {}, "note": "TG_OWNER_USER_ID/TG_REPORT_BOT_TOKEN unset"}
    _refuse_if_shared_poller(token)
    import requests

    state_file = config.DATA_DIR / "tg_offset.json"
    try:
        state = json.loads(state_file.read_text())
    except (OSError, ValueError):
        state = {"offset": 0}
    try:
        resp = requests.get(f"https://api.telegram.org/bot{token}/getUpdates",
                            params={"offset": state.get("offset", 0), "timeout": 0,
                                    "allowed_updates": '["message"]'}, timeout=20)
    except requests.RequestException as e:
        raise Denied(f"getUpdates network failure: {type(e).__name__}: {e}") from e
    try:
        r = resp.json()
    except ValueError:
        raise Denied(f"getUpdates returned non-JSON (HTTP {resp.status_code})")
    if not r.get("ok"):
        code = r.get("error_code") or resp.status_code
        desc = str(r.get("description") or "")[:200]
        if code == 409:
            raise Denied(
                "getUpdates 409 Conflict — this bot token is being long-polled by another "
                f"process ({desc}). While that lasts approve/stop messages are NOT read; a gate "
                "poll must not be reported as success.")
        raise Denied(f"getUpdates failed HTTP {code}: {desc}")

    changed: dict = {}
    for upd in r.get("result", []):
        state["offset"] = upd["update_id"] + 1
        msg = upd.get("message") or {}
        if str((msg.get("from") or {}).get("id")) != str(owner):
            continue
        parts = (msg.get("text") or "").strip().lstrip("/").split()
        if not parts:
            continue
        cmd = parts[0].lower()
        try:
            if cmd == "approve" and len(parts) == 3 and parts[1].isdigit():
                changed[parts[1]] = approve(int(parts[1]), parts[2])["status"]
            elif cmd == "reject" and len(parts) == 2 and parts[1].isdigit():
                changed[parts[1]] = reject(int(parts[1]))["status"]
            elif cmd == "mode" and len(parts) >= 2:
                changed["mode"] = policy.set_mode(parts[1])
            elif cmd == "stop":
                from . import guard

                guard.kill("telegram stop")
                changed["kill"] = "on"
            elif cmd == "go":
                from . import guard

                guard.unkill()
                changed["kill"] = "off"
        except (Denied, SystemExit) as e:
            # One bad command (wrong code, expired gate) must not
            # cancel the other commands in the same batch.
            changed[parts[1] if len(parts) > 1 else cmd] = f"error: {e}"
    state_file.write_text(json.dumps(state))
    return {"updated": changed}
