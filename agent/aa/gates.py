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
    """Payload gate dengan calldata UTUH + jejak panjang/hash.

    Dulu caller memotong `data[:4000]` sebelum `_hash`, jadi dua transaksi yang
    sama di 4000 karakter pertama punya hash identik dan satu approval berlaku
    untuk keduanya (audit 16 Des, P0 #2). Yang dipotong hanya teks ringkasan.
    """
    return {**payload, "data": data, "data_len": len(data),
            "data_sha256": hashlib.sha256(data.encode()).hexdigest()[:16]}


def _ttl() -> int:
    return int(policy.limits().get("gate_ttl_minutes", 720))


def pending_for(payload: dict) -> dict | None:
    # 'undelivered' ikut dianggap ada: kalau tidak, setiap percobaan ulang membuat gate
    # baru dan tabelnya penuh gate mati yang tidak bisa disetujui siapa pun.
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
    # Kode gate = kredensial. DM owner saja; grup forum berisi anggota lain.
    delivered = notify.send_owner(notify.gate_message(gid, kind, summary, code), silent=False)
    if not delivered:
        # Dua kasus yang sangat berbeda, jangan disamakan:
        #
        # 1. Owner TIDAK dikonfigurasi (dev/CI/shell lokal). send_owner mencetak kode ke
        #    stderr — operator yang menjalankan perintah tetap melihatnya, jadi gate ini
        #    masih bisa disetujui. Status tetap 'pending'.
        # 2. Owner ADA tapi pengiriman gagal (bot mati, token salah, jaringan). Kode
        #    benar-benar tidak sampai ke siapa pun -> gate mati sampai TTL habis.
        #    Tandai 'undelivered' supaya `aa gate list` memperingatkan dan
        #    `aa gate resend` bisa membuat kode baru.
        if notify.owner_id():
            db.execute("UPDATE gates SET status='undelivered' WHERE id=?", (gid,))
            db.event("gate", f"#{gid} kode GAGAL terkirim ke owner (cek TG_OWNER_USER_ID)",
                     level="error")
            log.error("gate #%s dibuat TANPA kode terkirim — jalankan `aa gate resend %s`", gid, gid)
        else:
            db.event("gate", f"#{gid} owner belum dikonfigurasi — kode dicetak ke stderr",
                     level="warn")
    return gid


def resend(gid: int) -> dict:
    """Kirim ulang kode gate yang belum terkirim / belum diputus.

    Kode lama tidak bisa dipulihkan (yang disimpan hanya sha256), jadi kode BARU
    dibuat dan code_hash ditimpa. Aman karena gate belum pernah dipakai: status
    pending/undelivered berarti belum ada yang menyetujui apa pun.
    """
    row = db.one("SELECT * FROM gates WHERE id=?", (gid,))
    if not row:
        raise SystemExit(f"gate #{gid} tidak ada")
    if row["status"] not in ("pending", "undelivered"):
        raise SystemExit(f"gate #{gid} berstatus '{row['status']}' — hanya pending/undelivered "
                         f"yang bisa dikirim ulang")
    code = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(6))
    db.execute("UPDATE gates SET code_hash=?, status='pending' WHERE id=?",
               (hashlib.sha256(code.encode()).hexdigest(), gid))
    payload = json.loads(row["payload"] or "{}")
    ok = notify.send_owner(notify.gate_message(gid, row["kind"], row["summary"], code), silent=False)
    if ok:
        db.event("gate", f"#{gid} kode dikirim ulang ke owner")
    else:
        db.execute("UPDATE gates SET status='undelivered' WHERE id=?", (gid,))
        db.event("gate", f"#{gid} kode GAGAL dikirim ulang", level="error")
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
    # Hash-only: kode plaintext tidak pernah disimpan (kolom `code` sudah dimigrasi keluar).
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
    # 'undelivered' = gate yang kodenya tidak pernah sampai; tanpa ditampilkan di daftar
    # pending, operator tidak punya cara melihat gate mana yang butuh `aa gate resend`.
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
    """Return satu gate lengkap + payload. Dipakai bot tracker untuk mapping
    approve → origin → resume kartu needs_operator yang terkait."""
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
# Nama unit tracker boleh beda per instalasi; override dengan AA_TRACKER_UNIT.
TRACKER_UNIT = config.env("AA_TRACKER_UNIT", "airdrop-tracker")


def _refuse_if_shared_poller(token: str) -> None:
    """Dua getUpdates pada token yang sama = update saling dicuri (offset saling menimpa).

    Bot tracker memegang long-poll token ini. Kalau service-nya hidup dan memakai
    token yang sama, poll di sini DILARANG — perintah operator dibaca di sana.
    Override sadar: AA_ALLOW_SHARED_POLL=1 (hanya setelah bot tracker dimatikan).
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
            f"poll gate DITOLAK: bot tracker ({TRACKER_UNIT}) aktif memakai token yang "
            "sama dan sudah memegang long-poll. Dua poller = update saling dicuri. Perintah "
            "approve/stop dibaca bot tracker — kirim ke sana. Untuk memaksa: matikan service "
            "lalu set AA_ALLOW_SHARED_POLL=1.")


def poll_telegram() -> dict:
    """Ingest `approve <id> <CODE>` / `reject <id>` / `mode ...` / `stop` / `go` from the owner only.

    Honest by construction: kalau Telegram menjawab `ok:false` (termasuk 409 Conflict karena
    long-poll proses lain), fungsi ini RAISE — bukan pulang dengan `updated:{}` yang terbaca
    "sehat" padahal buta. Cron penjaga bergantung pada exit code, bukan pada isi pesan.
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
        raise Denied(f"getUpdates gagal jaringan: {type(e).__name__}: {e}") from e
    try:
        r = resp.json()
    except ValueError:
        raise Denied(f"getUpdates balas non-JSON (HTTP {resp.status_code})")
    if not r.get("ok"):
        code = r.get("error_code") or resp.status_code
        desc = str(r.get("description") or "")[:200]
        if code == 409:
            raise Denied(
                "getUpdates 409 Conflict — bot token ini sedang di-long-poll proses lain "
                f"({desc}). Selama itu pesan approve/stop TIDAK terbaca; poll gate tidak sah "
                "dilaporkan sukses.")
        raise Denied(f"getUpdates gagal HTTP {code}: {desc}")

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
            # Satu perintah salah (kode keliru, gate kedaluwarsa) tidak boleh
            # membatalkan perintah lain di batch yang sama.
            changed[parts[1] if len(parts) > 1 else cmd] = f"error: {e}"
    state_file.write_text(json.dumps(state))
    return {"updated": changed}
