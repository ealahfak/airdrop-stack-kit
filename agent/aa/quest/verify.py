"""Quest verification — does the page actually say we're done?

The runner has always marked a run `done` when it survived its steps. That is
"steps completed", not "quest completed": a soft-failed click, a "Connect wallet"
that opened a modal nobody closed, or a site that simply doesn't have the button
all end the same way — green.

This module makes the difference explicit. Three verdicts:

    verified    a `done` marker is visible AND no `blocked` marker contradicts it
    unverified  steps ran, nothing proves the outcome (the honest default)
    failed      a `blocked` marker is visible (wallet not connected, wrong network)

Evidence is read in this order, strongest first:

    1. declared status   an element carrying `data-status="completed"` /
                         `aria-checked="true"` — the site stating a fact
    2. page text         prose, with form-control labels stripped out. A filter
                         labelled "Hide completed" describes a click, not a state
    3. quest YAML        `verify: {selector: ...}` or `verify: {js: ...}` for sites
                         that expose neither, so a template can point at the real signal

Markers come from the quest YAML (`done_markers` / `blocked_markers`), else the
platform adapter *extended onto* the generic set, else the generic set alone.

Nothing here touches the browser directly — it takes a `Browser` and reads state.
"""
from __future__ import annotations

import re

from ..log import get_logger

log = get_logger("verify")

VERIFIED, UNVERIFIED, FAILED = "verified", "unverified", "failed"

# Contradiction first: "not connected" contains "connect", so blocked wins ties.
GENERIC_BLOCKED = (
    "not connected", "wallet not connected", "connect your wallet", "connect wallet",
    "hubungkan wallet", "wrong network", "switch network", "unsupported network",
    "please connect", "reconnect wallet", "signature rejected", "user rejected",
    "transaction failed", "insufficient funds", "not eligible", "you are not eligible",
    "captcha failed", "verify you are human", "access denied", "not available in your region",
)
GENERIC_DONE = (
    "completed", "complete", "verified", "claimed", "success", "successful",
    "already checked in", "checked in", "check-in complete", "task complete",
    "selesai", "berhasil", "sudah check-in", "sudah klaim",
)

# Status attribute values that mean "the site says this is done" / "not done".
DONE_STATUS = {"completed", "complete", "done", "verified", "claimed", "success", "true", "checked"}
BLOCKED_STATUS = {"pending", "locked", "failed", "error", "blocked", "false", "incomplete"}

# A marker longer than a button label is prose, not a state word.
_MAX_MARKER_LEN = 40

# Control-label phrases. A page says "Hide completed" because clicking it would
# hide finished rows — the word describes an action, not a state. Stripped before
# any matching so a filter can never be read as a completion.
_CONTROL_RE = re.compile(
    r"\b(?:hide|show|view|filter|sort(?:\s+by)?|see|display|toggle)\s+"
    r"(?:all\s+)?(?:the\s+)?(?:completed|complete|done|finished|pending|active|archived)\b"
    r"|\b(?:completed|complete|done|finished|pending)\s+(?:tasks?|quests?|missions?|items?)\s*:?\s*\d*"
    r"|\b\d+\s*/\s*\d+\s*(?:completed|done)\b",
    re.I,
)

# Suffixes that turn a done-word into a different word: "complete"+"d" = completed
# is fine (same meaning), but "in"+"complete", "un"+"successful" are not. The left
# boundary check handles prefixes; this list handles the trailing cases where a
# longer word merely *contains* the marker ("success" inside "successfully" is a
# real completion, "success" inside "unsuccessful" is not — the negator catches it).
_NEGATORS = ("not ", "no ", "belum ", "tidak ", "cannot ", "can't ", "un", "n't ", "non-")


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").lower()).strip()


def _word_hit(text: str, marker: str) -> bool:
    """True when `marker` occurs as a word, not glued inside a longer word.

    Kills the substring class that made "incomplete" read as "complete": a match
    is rejected when the character immediately before it is a letter or digit.
    """
    start = 0
    while True:
        i = text.find(marker, start)
        if i < 0:
            return False
        start = i + len(marker)
        before = text[i - 1] if i else " "
        if before.isalnum():
            continue
        return True


def _negated(text: str, marker: str) -> bool:
    """True when every occurrence of `marker` is preceded by a negator."""
    idx, seen_any, all_negated = 0, False, True
    while True:
        i = text.find(marker, idx)
        if i < 0:
            break
        seen_any = True
        before = text[max(0, i - 12):i]
        if not any(before.rstrip().endswith(n.strip()) or n in before for n in _NEGATORS):
            all_negated = False
            break
        idx = i + len(marker)
    return seen_any and all_negated


def _strip_controls(text: str) -> str:
    """Remove control-label phrases before matching.

    "Hide completed" / "Completed tasks: 12" describe a control or a counter. Once
    removed, the remaining text is what the page is actually asserting.
    """
    return _norm(_CONTROL_RE.sub(" ", text))


def _hits(text: str, markers) -> list[str]:
    out = []
    for m in markers or ():
        m = _norm(m)
        if not m or len(m) > _MAX_MARKER_LEN:
            continue
        if _word_hit(text, m) and m not in out:
            out.append(m)
    return out


def markers(q: dict, adapter=None) -> tuple[list[str], list[str]]:
    """Resolve (done, blocked) marker lists.

    Quest YAML is an explicit override. Otherwise the platform adapter *extends* the
    generic set — replacing it used to drop phrases like "checked in" that every
    adapter but no adapter-specific list carried.
    """
    q_done, q_blocked = q.get("done_markers"), q.get("blocked_markers")
    a_done = list(getattr(adapter, "done_markers", None) or ())
    a_blocked = list(getattr(adapter, "blocked_markers", None) or ())

    done = list(q_done) if q_done else list(dict.fromkeys(list(GENERIC_DONE) + a_done))
    blocked = list(q_blocked) if q_blocked else list(dict.fromkeys(list(GENERIC_BLOCKED) + a_blocked))
    return done, blocked


def _status_verdict(status_rows) -> tuple[str | None, list[str]]:
    """Read declared status attributes. Returns (state or None, evidence).

    A site that marks its own rows `data-status="completed"` is stating a fact, so
    this outranks any wording on the page. Conflicting rows (one completed, one
    pending) prove nothing about *this* quest, so they resolve to None.
    """
    done_rows, blocked_rows = [], []
    for row in status_rows or ():
        val = (row.get("status") or row.get("flag") or "").strip().lower()
        if not val:
            continue
        label = f"{val}:{row.get('text', '')[:40]}"
        if val in DONE_STATUS:
            done_rows.append(label)
        elif val in BLOCKED_STATUS:
            blocked_rows.append(label)

    if blocked_rows and not done_rows:
        return FAILED, blocked_rows
    if done_rows and not blocked_rows:
        return VERIFIED, done_rows
    return None, done_rows + blocked_rows


async def _read(b) -> dict:
    """Read page state, preferring the structured reader when the browser has one.

    Modal text is included on purpose. A quest that succeeds in a dialog ("Daily
    reward claimed", "Successfully claimed") loses its only proof the moment the
    dialog auto-closes — polyester closed it before the verify step read the page,
    so a run that really claimed reported `no completion marker on page`. Reading
    dialogs (and any live toast) alongside body text keeps the evidence.
    """
    if hasattr(b, "state"):
        try:
            data = await b.state()
            body = data.get("text", "") or ""
            extra = await _overlay_text(b)
            return {"text": _norm(body + " " + extra), "status": data.get("status") or []}
        except Exception as e:  # noqa: BLE001
            log.warning("state() failed, falling back to text(): %s", e)
    try:
        body = await b.text()
    except Exception:  # noqa: BLE001
        body = ""
    return {"text": _norm(body + " " + await _overlay_text(b)), "status": []}


async def _overlay_text(b) -> str:
    """Teks dari dialog/toast yang sedang tampil.

    Dipisah karena `body.innerText` kadang tidak memuat isi dialog yang dirender
    lewat portal (React/Radix memindahkannya ke luar root aplikasi).
    """
    try:
        return await b.page.evaluate(
            r"""() => {
              const vis = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
              const nodes = [...document.querySelectorAll(
                '[role=dialog],[role=alertdialog],[aria-modal=true],[role=status],[role=alert],' +
                '[data-sonner-toast],[class*=toast],[class*=Toast],[class*=notification]'
              )].filter(vis);
              return nodes.map(n => (n.innerText || '').trim()).filter(Boolean).join(' \n ');
            }"""
        ) or ""
    except Exception:  # noqa: BLE001
        return ""


async def snapshot(b, q: dict | None = None) -> dict:
    """Capture page state before the steps run, for delta comparison later.

    When the quest verifies through an explicit selector, its visibility is
    recorded too. A selector that is already visible before any step ran is page
    furniture — it cannot be evidence that our steps did anything, and without
    this a returning visitor's page verifies itself.
    """
    try:
        data = await _read(b)
        snap = {"text": _strip_controls(data["text"]), "status": data.get("status") or []}
        mode = (q or {}).get("verify")
        if isinstance(mode, dict) and mode.get("selector"):
            # Instant check, not a wait: at baseline time the marker is expected to
            # be absent, so waiting the full timeout would burn seconds on every
            # run that behaves correctly.
            try:
                page = getattr(b, "page", None)
                snap["selector_visible"] = bool(
                    await page.locator(mode["selector"]).first.is_visible()) if page else False
            except Exception:  # noqa: BLE001 — unknown is not visible
                snap["selector_visible"] = False
            snap["selector"] = mode["selector"]
        return snap
    except Exception as e:  # noqa: BLE001 — no baseline means no delta, not a crash
        log.warning("snapshot failed: %s", e)
        return {"text": "", "status": []}


async def check(b, q: dict, adapter=None, before: dict | None = None) -> dict:
    """Read the page and return {state, reason, done_markers, blocked_markers, evidence}.

    `q['verify']` may be:
        auto (default)  status attributes, then text markers
        none            pure on-chain work — proof is the tx receipt
        {selector: s}   CSS selector that must be visible
        {js: expr}      expression evaluated in the page, truthy means done

    `before` is the snapshot taken before the steps ran. When supplied, a generic
    marker only counts if it APPEARED — a word that was already on the page proves
    nothing about what our steps accomplished.
    """
    mode = q.get("verify")

    if isinstance(mode, str) and mode.lower() == "none":
        return {"state": UNVERIFIED, "reason": "verify: none (proof is the tx receipt)",
                "done_markers": [], "blocked_markers": [], "evidence": {}}

    # --- explicit selector / js verification -----------------------------------
    if isinstance(mode, dict) and mode.get("selector"):
        try:
            found = await b.visible(mode["selector"], timeout=int(mode.get("timeout", 5000)))
        except Exception as e:  # noqa: BLE001
            return {"state": UNVERIFIED, "reason": f"selector check failed: {type(e).__name__}",
                    "done_markers": [], "blocked_markers": [], "evidence": {}}
        if found and (before or {}).get("selector_visible"):
            # The marker was already there before the steps ran. Counting it would
            # let a page that was completed in an earlier session verify itself on
            # a run that did nothing — the exact false positive this baseline exists
            # to prevent, and the reason a stale profile looked like a success.
            return {"state": UNVERIFIED,
                    "reason": f"selector already visible before steps: {mode['selector']}",
                    "done_markers": [], "blocked_markers": [],
                    "evidence": {"selector": mode["selector"], "preexisting": True}}
        state = VERIFIED if found else UNVERIFIED
        return {"state": state,
                "reason": f"selector {'visible' if found else 'absent'}: {mode['selector']}",
                "done_markers": [mode["selector"]] if found else [],
                "blocked_markers": [], "evidence": {"selector": mode["selector"]}}

    if isinstance(mode, dict) and mode.get("js"):
        try:
            val = await b.page.evaluate(mode["js"])
        except Exception as e:  # noqa: BLE001
            return {"state": UNVERIFIED, "reason": f"js check failed: {type(e).__name__}",
                    "done_markers": [], "blocked_markers": [], "evidence": {}}
        # A JS verdict may be a plain truthy value (old contract) or a dict that
        # states its own verdict. Treating every truthy dict as done was a real
        # false positive: {status: 'blocked'} is truthy, so a gated faucet reported
        # "verified" on a run that claimed nothing. Honour an explicit status.
        if isinstance(val, dict) and "status" in val:
            raw = str(val.get("status") or "").strip().lower()
            reason = str(val.get("reason") or "")[:200]
            if raw in ("done", "verified", "complete", "completed", "success", "ok"):
                return {"state": VERIFIED, "reason": reason or f"js status={raw}",
                        "done_markers": [reason or raw], "blocked_markers": [],
                        "evidence": {"js": val}}
            if raw in ("blocked", "failed", "error", "denied"):
                return {"state": FAILED, "reason": reason or f"js status={raw}",
                        "done_markers": [], "blocked_markers": [reason or raw],
                        "evidence": {"js": val}}
            # unknown / pending / anything else: no verdict claimed, no verdict given
            return {"state": UNVERIFIED, "reason": reason or f"js status={raw or 'empty'}",
                    "done_markers": [], "blocked_markers": [], "evidence": {"js": val}}
        # String adalah VERDICT, bukan truthiness. Bug produksi 3 Des: template
        # mengembalikan 'unknown' (string non-kosong = truthy) lalu dicap verified
        # padahal halaman sudah about:blank. Hanya kata verdict yang boleh menang.
        if isinstance(val, bool):
            state = VERIFIED if val else UNVERIFIED
        else:
            word = str(val or "").strip().lower()
            if word in ("claimed", "done", "verified", "complete", "completed", "success", "ok"):
                state = VERIFIED
            elif word in ("blocked", "failed", "error", "denied"):
                state = FAILED
            else:
                state = UNVERIFIED
        return {"state": state, "reason": f"js returned {val!r}",
                "done_markers": [str(val)] if state == VERIFIED else [],
                "blocked_markers": [str(val)] if state == FAILED else [],
                "evidence": {"js": val}}

    # --- default: declared status, then text -----------------------------------
    try:
        data = await _read(b)
    except Exception as e:  # noqa: BLE001 — a dead page is unverified, not verified
        log.warning("verify read failed: %s", e)
        return {"state": UNVERIFIED, "reason": f"page text unreadable: {type(e).__name__}",
                "done_markers": [], "blocked_markers": [], "evidence": {}}

    text = _strip_controls(data["text"])
    done_m, blocked_m = markers(q, adapter)

    blocked_hits = _hits(text, blocked_m)
    if blocked_hits:
        return {"state": FAILED, "reason": "blocking marker visible",
                "done_markers": [], "blocked_markers": blocked_hits,
                "evidence": {"blocked": blocked_hits}}

    # Declared status beats wording: it is the site asserting the fact.
    state, status_evidence = _status_verdict(data["status"])
    if state == VERIFIED:
        return {"state": VERIFIED, "reason": "declared status: completed",
                "done_markers": status_evidence, "blocked_markers": [],
                "evidence": {"status": status_evidence}}
    if state == FAILED:
        return {"state": FAILED, "reason": "declared status: not completed",
                "done_markers": [], "blocked_markers": status_evidence,
                "evidence": {"status": status_evidence}}

    done_hits = _hits(text, done_m)
    # A marker that only appears inside a negation ("not completed", "belum selesai")
    # is not evidence of completion — drop it before deciding.
    done_hits = [m for m in done_hits if not _negated(text, m)]

    if done_hits:
        # Two ways a text marker earns a verdict:
        #   * explicit  — the template author picked this phrase for this quest
        #   * delta     — the phrase was NOT on the page before our steps ran
        # A generic phrase that was already present is page furniture (a filter, a
        # marketing blurb) and proves nothing about what we did.
        explicit = set(_norm(m) for m in (q.get("done_markers") or ())) | set(
            _norm(m) for m in (getattr(adapter, "done_markers", None) or ()))
        strong = [m for m in done_hits if m in explicit]

        if before is not None:
            base_text = before.get("text", "")
            appeared = [m for m in done_hits if not _word_hit(base_text, m)]
            strong = list(dict.fromkeys(strong + appeared))

        if strong:
            return {"state": VERIFIED, "reason": "completion marker appeared",
                    "done_markers": strong, "blocked_markers": [],
                    "evidence": {"text": strong}}
        return {"state": UNVERIFIED,
                "reason": "completion words already on page before steps — declare done_markers or verify:selector",
                "done_markers": done_hits, "blocked_markers": [],
                "evidence": {"weak": done_hits}}

    return {"state": UNVERIFIED, "reason": "no completion marker on page",
            "done_markers": [], "blocked_markers": [],
            "evidence": {"status": status_evidence}}


def is_ok(state: str) -> bool:
    return state == VERIFIED
