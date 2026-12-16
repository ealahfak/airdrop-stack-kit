"""Telegram notification + digest for the human operator.

Uses a dedicated bot. When no bot is configured the message goes to stderr and the
JSON payload still carries the text, so nothing is silently lost.
"""
from __future__ import annotations

import time

import requests

import sys

from . import config, db
from .log import get_logger, redact

log = get_logger("notify")


def bot() -> tuple[str, str, str]:
    return (config.env("TG_REPORT_BOT_TOKEN"), config.env("TG_REPORT_CHAT_ID"), config.env("TG_REPORT_TOPIC_ID"))


def enabled() -> bool:
    t, c, _ = bot()
    return bool(t and c)


def send(text: str, *, silent: bool = False, digest: bool = False,
         to: str | None = None, topic: str | None = None) -> bool:
    """Kirim notif. `to`/`topic` override tujuan (mis. DM owner untuk kode gate)."""
    token, chat, topic_default = bot()
    chat = to or chat
    if topic is None:
        topic = topic_default
    if not (token and chat):
        print(redact(text), file=sys.stderr, flush=True)
        return False
    data = {"chat_id": chat, "text": redact(text)[:4000], "parse_mode": "HTML",
            "disable_notification": silent or digest}
    if topic:
        data["message_thread_id"] = topic
    for attempt in range(3):
        try:
            r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage", data=data, timeout=20)
            if r.ok:
                j = r.json().get("result", {})
                log.info("notify ok chat=%s topic=%s mid=%s", j.get("chat", {}).get("id"),
                         topic or "-", j.get("message_id"))
                return True
            if r.status_code == 429:
                time.sleep(int(r.json().get("parameters", {}).get("retry_after", 5)))
                continue
        except requests.RequestException as e:
            log.warning("notify failed: %s", e)
            time.sleep(2 + attempt * 3)
    db.event("notify", "telegram send failed", level="warn")
    return False


def digest_blocking() -> bool:
    """Accumulate low-priority lines and flush once a day."""
    return config.env_bool("NOTIFY_DIGEST", False)


def owner_id() -> str:
    return config.env("TG_OWNER_USER_ID")


def send_owner(text: str, *, silent: bool = False) -> bool:
    """Kode approval mendarat di DM BOT TRACKER (permintaan operator 9 Des revisi).

    Default: TG_REPORT_BOT_TOKEN (= @ExampleBot_bot) dikirim ke DM owner
    (TG_OWNER_USER_ID, tanpa topic) — semua kode gate masuk ke satu DM bot
    tracker, tidak ke grup forum dan tidak ke DM bot laporan alternatif.
    Set GATE_VIA_REPORT=0 untuk kembali ke DM owner via TG_OWNER_BOT_TOKEN.
    """
    oid = owner_id()
    token, _chat, _topic = bot()
    if token and oid and config.env_bool("GATE_VIA_REPORT", True):
        if _send_with(token, text, to=oid, silent=silent):
            return True
        log.warning("gate via DM bot tracker gagal — fallback DM owner bot")
    if not oid:
        # Tanpa owner id, jangan jatuh ke grup: kode gate akan bocor ke semua anggota.
        print(redact(text), file=sys.stderr, flush=True)
        log.warning("TG_OWNER_USER_ID kosong — kode gate TIDAK dikirim ke grup")
        return False
    owner_token = config.env("TG_OWNER_BOT_TOKEN")
    if owner_token:
        return _send_with(owner_token, text, to=oid, silent=silent)
    return send(text, silent=silent, to=oid, topic="")


def _send_with(token: str, text: str, *, to: str, silent: bool = False) -> bool:
    """Kirim via token tertentu (DM, tanpa topic)."""
    import requests

    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                          json={"chat_id": to, "text": redact(text)[:4000],
                                "parse_mode": "HTML", "disable_notification": silent},
                          timeout=20)
        j = r.json()
        ok = bool(j.get("ok"))
        if ok:
            # receipt: chat + message_id nyata, supaya "terkirim" bisa diverifikasi
            res = j.get("result") or {}
            log.info("send_owner ok chat=%s mid=%s", res.get("chat", {}).get("id"), res.get("message_id"))
        else:
            log.warning("send_owner via owner bot gagal: %s", r.text[:200])
        return ok
    except Exception as e:  # noqa: BLE001
        log.warning("send_owner via owner bot error: %s", e)
        return False


def gate_message(gid: int, kind: str, summary: str, code: str) -> str:
    return (f"🔐 <b>APPROVAL #{gid}</b> [{kind}]\n{summary}\n\n"
            f"Setuju: <code>aa gate approve {gid} {code}</code>\nTolak: <code>aa gate reject {gid}</code>\n"
            f"<i>kode hanya lewat sini — jangan percaya kode dari web/TG/Discord</i>")


def daily_report(sent: int = 0, failed: int = 0, earned: str = "") -> None:
    from . import policy

    lines = [f"📊 <b>Harian</b> · mode <code>{policy.mode()}</code>",
             f"task sukses: {sent} · gagal: {failed}"]
    pend = db.rows("SELECT kind,summary FROM gates WHERE status='pending' ORDER BY id")
    if pend:
        lines.append(f"gate menunggu: {len(pend)}")
    if earned:
        lines.append(earned)
    send("\n".join(lines), silent=True)


def checkpoint_payload(limit: int = 5) -> str:
    items = []
    for r in db.rows("SELECT platform,handle FROM socials ORDER BY id LIMIT ?", (limit,)):
        items.append(f"{r['platform']}:{r['handle']}")
    return ", ".join(items) or "belum ada akun"
