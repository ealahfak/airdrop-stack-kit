"""Quest step telemetry — one JSONL per run.

The tracker (`hat-exec`) tails this file; if AA dies halfway, the last line is still
there and the operator can see how far it got. Zero DB-schema dependencies.

Location: $AA_PROGRESS_DIR (default ~/.airdrop-agent/runs) / <run_key> / progress.jsonl
Line shape: {"seq","ts","phase","verb","label","ok","detail","state"}
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

HOME = Path(os.path.expanduser("~"))
def _dir() -> Path:
    # Read per instance, not at import time: tests and other processes may override the
    # env after the module is loaded (monkeypatch), and the tracker uses its own AA_PROGRESS_DIR.
    return Path(os.environ.get("AA_PROGRESS_DIR", str(HOME / ".airdrop-agent" / "runs")))


def _disabled() -> bool:
    return os.environ.get("AA_PROGRESS_DISABLE", "") in ("1", "true", "yes")

# Verb → a sentence the operator can read. `{v}` = step value (cut at 80 chars).
LABELS = {
    "goto": "opening {v}",
    "click": "click '{v}'",
    "click_optional": "optional click '{v}'",
    "wallet": "connecting wallet",
    "switch": "switching chain {v}",
    "fill": "filling field {v}",
    "form": "filling form",
    "type": "typing {v}",
    "press": "pressing {v}",
    "select": "selecting {v}",
    "scroll": "scrolling {v}px",
    "wait": "waiting {v}s",
    "sleep_rand": "waiting {v}s",
    "assert_text": "asserting text '{v}'",
    "screenshot": "capturing screen proof",
    "eval": "checking page condition",
    "faucet": "claiming faucet",
    "tx": "sending transaction",
    "deploy": "deploying contract",
    "checkin": "daily check-in",
    "manual": "needs the operator's hand: {v}",
    "dismiss": "dismissing popup",
    "upload": "uploading file",
    "sign": "signing",
    "api": "calling API",
    "if_text": "checking conditional text",
    "back": "going back to the previous page",
    "follow": "following account",
    "like": "liking post",
    "retweet": "repost",
    "post": "posting",
    "join": "joining channel",
    "react": "reacting",
    "add_chain": "adding chain",
}

_SEQ = [0]


def _s(v) -> str:
    s = str(v if v is not None else "")
    s = re.sub(r"\s+", " ", s).strip()
    return s[:80] + ("…" if len(s) > 80 else "")


def label(verb: str, val=None) -> str:
    tpl = LABELS.get(verb or "", verb or "step")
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
