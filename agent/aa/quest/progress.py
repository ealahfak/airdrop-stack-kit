"""Telemetri langkah quest — satu JSONL per run.

Tracker (`hat-exec`) men-tail file ini; kalau AA mati di tengah, baris terakhir tetap
ada dan operator bisa melihat sampai mana ia sempat. Nol dependensi skema DB.

Lokasi: $AA_PROGRESS_DIR (default ~/.airdrop-agent/runs) / <run_key> / progress.jsonl
Bunyi baris: {"seq","ts","phase","verb","label","ok","detail","state"}
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

HOME = Path(os.path.expanduser("~"))
def _dir() -> Path:
    # Dibaca per instance, bukan saat import: tes & proses lain bisa meng-override env
    # setelah modul dimuat (monkeypatch), dan tracker memakai AA_PROGRESS_DIR sendiri.
    return Path(os.environ.get("AA_PROGRESS_DIR", str(HOME / ".airdrop-agent" / "runs")))


def _disabled() -> bool:
    return os.environ.get("AA_PROGRESS_DISABLE", "") in ("1", "true", "yes")

# Verb → kalimat yang bisa dibaca operator. `{v}` = nilai langkah (dipotong 80 char).
LABELS = {
    "goto": "membuka {v}",
    "click": "klik '{v}'",
    "click_optional": "klik opsional '{v}'",
    "wallet": "menyambungkan wallet",
    "switch": "ganti jaringan {v}",
    "fill": "isi kolom {v}",
    "form": "isi form",
    "type": "ketik {v}",
    "press": "tekan {v}",
    "select": "pilih {v}",
    "scroll": "gulir {v}px",
    "wait": "tunggu {v}s",
    "sleep_rand": "tunggu {v}s",
    "assert_text": "pastikan teks '{v}'",
    "screenshot": "ambil bukti layar",
    "eval": "periksa kondisi halaman",
    "faucet": "klaim faucet",
    "tx": "kirim transaksi",
    "deploy": "deploy kontrak",
    "checkin": "check-in harian",
    "manual": "butuh tangan operator: {v}",
    "dismiss": "tutup popup",
    "upload": "unggah berkas",
    "sign": "tanda tangan",
    "api": "panggil API",
    "if_text": "cek teks bersyarat",
    "back": "kembali ke halaman sebelumnya",
    "follow": "follow akun",
    "like": "like postingan",
    "retweet": "repost",
    "post": "posting",
    "join": "join kanal",
    "react": "beri reaksi",
    "add_chain": "tambah jaringan",
}

_SEQ = [0]


def _s(v) -> str:
    s = str(v if v is not None else "")
    s = re.sub(r"\s+", " ", s).strip()
    return s[:80] + ("…" if len(s) > 80 else "")


def label(verb: str, val=None) -> str:
    tpl = LABELS.get(verb or "", verb or "langkah")
    if isinstance(val, dict):
        v = val.get("text") or val.get("url") or val.get("selector") or val.get("name") or ""
    else:
        v = val
    try:
        return tpl.format(v=_s(v)) if "{" in tpl else tpl
    except Exception:
        return tpl


def key(run_id, quest: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(quest).lower()).strip("-")[:40]
    return f"r{run_id}-{slug}"


class Progress:
    def __init__(self, run_key: str):
        self.key = run_key
        self.path = _dir() / run_key / "progress.jsonl"
        self.seq = 0
        self._fh = None
        if _disabled():
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._fh = self.path.open("a", encoding="utf-8")
        except OSError:
            self._fh = None

    def _w(self, phase: str, **kw) -> None:
        if not self._fh:
            return
        self.seq += 1
        row = {"seq": self.seq, "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
               "phase": phase, **kw}
        try:
            self._fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            self._fh.flush()
        except OSError:
            pass

    def begin(self, quest: str, identity: str, total: int) -> None:
        self._w("begin", quest=quest, identity=identity, total=total)

    def step_start(self, idx: int, verb: str, val, attempt: int = 1) -> None:
        self._w("step", idx=idx, verb=verb, label=label(verb, val), ok=None, attempt=attempt)

    def step_done(self, idx: int, verb: str, val, out) -> None:
        detail = _s(json.dumps(out, ensure_ascii=False)) if isinstance(out, (dict, list)) else _s(out)
        self._w("step", idx=idx, verb=verb, label=label(verb, val), ok=True, detail=detail)

    def step_fail(self, idx: int, verb: str, val, err: str, attempt: int) -> None:
        self._w("step", idx=idx, verb=verb, label=label(verb, val), ok=False, attempt=attempt,
                detail=_s(err))

    def step_softfail(self, idx: int, verb: str, val, err: str) -> None:
        self._w("step", idx=idx, verb=verb, label=label(verb, val), ok=False,
                detail="soft-fail: " + _s(err))

    def end(self, status: str, reason: str = "", verdict: str = "") -> None:
        self._w("end", status=status, reason=_s(reason), verdict=verdict)
        if self._fh:
            try:
                self._fh.close()
            except OSError:
                pass
            self._fh = None
