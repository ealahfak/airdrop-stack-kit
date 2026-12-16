#!/usr/bin/python3
"""F3 — LLM enrichment lane (agent side). Flag from the tracker DB (Settings → LLM).
Enrich tier S/A cards that have no enrichment yet: fact-check claims via the Hermes provider.
Plus option D: enrichment of WORK projects (projects.enrichment column) from local evidence.
Failure = fail-open (the card stays intact); fail streak >=10 (breaker) = skip until a manual reset.
Empty output = healthy silent (no-agent cron).

MERGE 30 Nov 2026: there used to be TWO files — live `hat-enrich.py` (cards only, +mark
job_ok) and the repo `enrich.py` (cards + projects, no mark). The option D feature was
stillborn because cron ran the live version. Now one file: the job_ok mark FROM live +
the project block FROM the repo. The repo scripts/hat-enrich.py = a copy of this file.

CHAIN 2 Dec 2026 (F3 audit): this lane used to have its OWN provider list
(provider-b→provider-a, order measured 30 Nov) and IGNORED the `llm_provider` setting —
so the provider choice in the UI was dead for enrich, while hat-eval/missions/research/
updates all used provider_chain.py. Enrich now follows the same chain.
Three other defects closed at the same time:
  (1) an "all unknown" answer used to STOP the search and lock the item after
      3 tries — while the reasoning model (grok-4.6, 55-90s) answered
      unknown consistently even for projects that clearly had facts. Now unknown = move
      to the next provider in the same run; only when EVERY provider says unknown
      is that honest answer stored.
  (2) tries had no TTL → an item that once failed 3x stayed locked forever even after
      the model changed. Now there is a 7 day TTL + tries are reset automatically when
      the provider/model changes (enrich_chain_sig).
  (3) no per-item commit → a run cut short by cron/timeout lost every result.
"""
import atexit, json, os, re, socket, sqlite3, sys, time, urllib.error, urllib.request
from datetime import datetime, timezone, timedelta

# HAT_DB = test override (a DB copy). Without it, always the production DB.
DB = os.environ.get("HAT_DB", "./data/airdrop.db")
BREAKER_KEY = "llm_breaker_fails"
BREAKER_MAX = 10
# A card already enriched but with EVERY field empty used to be locked forever
# (enrichment IS NULL only matches once). Now it is retried at most 3x, then stops
# — with a TTL, so swapping model/provider can unlock it.
ENRICH_MAX_TRIES = 3
ENRICH_TRIES_TTL_DAYS = 7
CHAIN_SIG_KEY = "enrich_chain_sig"
now_iso = datetime.now(timezone.utc).isoformat()

_state = {"ok": False}


def _mark_exit():
    try:
        from hat_common import mark
        mark("enrich", _state["ok"])
    except Exception:
        pass


atexit.register(_mark_exit)
c = sqlite3.connect(DB, timeout=30)
c.row_factory = sqlite3.Row
c.execute("PRAGMA busy_timeout = 30000")   # the app writes concurrently (WAL) — wait, don't fail instantly
flag = lambda k: (c.execute("SELECT value FROM settings WHERE key=?", (k,)).fetchone() or [None])[0]

# --- flags (the app does zero inline LLM — Hermes reads & executes, K2) ---
if flag("llm_enabled") != "1":
    _state["ok"] = True
    sys.exit(0)  # silent: LLM switched off in the UI
if flag("llm_func_enrich") != "1":
    _state["ok"] = True
    sys.exit(0)

# the default must be a model that is ALIVE on the provider (deepseek-flash 404 → breaker trips every run)
model = flag("llm_model") or "deepseek-v4.1-flash"
provider_pref = flag("llm_provider") or ""
fails = int(flag(BREAKER_KEY) or 0)
if fails >= BREAKER_MAX:
    print(f"🚨 LLM breaker ACTIVE ({fails} fail streak) — enrichment held. Reset manually from Settings.")
    sys.exit(1)

# --- shared provider chain (same as hat-eval/missions/research/updates) ---
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    from provider_chain import build_chain, MODEL_FALLBACK
except Exception as e:  # noqa: BLE001
    print(f"🚨 provider_chain.py could not be loaded: {type(e).__name__}: {e}")
    sys.exit(1)

CHAIN = build_chain(provider_pref)
if not CHAIN:
    print("🚨 no provider key in ./.env.local — enrichment cannot run")
    sys.exit(1)

# Provider/model changed (operator swapped it in Settings) → unlock old tries.
# Without this, an item already 3x "unknown" would never be tried with the new model.
_sig = f"{provider_pref}|{model}"
_prev_sig = flag(CHAIN_SIG_KEY)
if _prev_sig != _sig:
    c.execute("DELETE FROM settings WHERE key LIKE 'enrich_tries:%'")
    c.execute(
        "INSERT INTO settings (key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (CHAIN_SIG_KEY, _sig),
    )
    c.commit()
    if _prev_sig is not None:
        print(f"🔁 provider/model changed ({_sig}) — enrichment tries lock reset")


def _tries(key: str) -> int:
    """Try count, with TTL: a count older than the TTL counts as 0.

    New format 'N|ISO'; the old format (plain int) still parses.
    """
    raw = (c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone() or [None])[0]
    if not raw:
        return 0
    s = str(raw)
    n_txt, _, ts_txt = s.partition("|")
    try:
        n = int(n_txt)
    except (TypeError, ValueError):
        return 0
    if ts_txt:
        try:
            if datetime.fromisoformat(ts_txt) < datetime.now(timezone.utc) - timedelta(days=ENRICH_TRIES_TTL_DAYS):
                return 0
        except ValueError:
            pass
    return n


def _bump_tries(key: str) -> None:
    c.execute(
        "INSERT INTO settings (key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, f"{_tries(key) + 1}|{now_iso}"),
    )


def _reset_tries(key: str) -> None:
    c.execute("DELETE FROM settings WHERE key=?", (key,))


def _is_fact(v) -> bool:
    """True only when the value is a FACT, not a marker of ignorance.

    Used to decide retries: "unknown" is stored honestly in the DB, but it does
    NOT count as a result — if it did, tries would reset every run and the
    project would be retried forever (burning tokens non-stop).
    """
    t = str(v or "").strip().lower()
    if t in ("", "null", "…", "..."):
        return False
    # "unknown — notes only show in-app points" is NOT a fact: it explains
    # ignorance. It used to slip through because it was not exactly "unknown" -> tries
    # reset every run -> the project retried forever.
    return not (t == "unknown" or t.startswith("unknown "))


def _blank_enrichment(raw_json, fields) -> bool:
    """True when the enrichment JSON exists but EVERY field the UI uses is empty."""
    if not raw_json:
        return True
    try:
        j = json.loads(raw_json)
    except Exception:
        return True
    # One definition of "fact" for the whole script: _is_fact. This spot used its own
    # comparison that treated "unknown — notes ..." as a fact while _is_fact
    # disagreed -> two functions with different opinions and the project stalled mid-queue.
    return not any(_is_fact(j.get(f)) for f in fields)


CARD_FIELDS = ("funding", "tokenomics", "x_followers")

# S/A cards with no enrichment yet — OR once filled but all empty and
# still under ENRICH_MAX_TRIES (previously: locked permanently).
_cand = c.execute(
    "SELECT id, name, links_json, body, enrichment FROM opportunities "
    "WHERE tier IN ('S','A') AND status='new' ORDER BY id"
).fetchall()
cards = []
for _r in _cand:
    if _blank_enrichment(_r["enrichment"], CARD_FIELDS) and _tries(f"enrich_tries:{_r['id']}") < ENRICH_MAX_TRIES:
        cards.append(_r)
    if len(cards) >= 3:
        break
# the "nothing eligible" gate MOVED to after the project block (previously: `if not cards: exit`
# here meant project enrichment NEVER ran once every card was enriched)

_errs: list[str] = []
_pfail: dict[str, int] = {}   # transient failure per provider WITHIN one run
_T0 = time.time()
# One run's time budget. A hanging provider makes 5 items = 8+ minutes;
# a 30m cron becomes a 27% duty cycle just for "unknown" answers. Items not yet
# processed are NOT punished (tries don't rise) — the next run continues.
RUN_BUDGET_S = int(os.environ.get("HAT_ENRICH_BUDGET", "300"))

# Per-attempt timeout. 90s used to hang the run for a full timeout when the
# provider hung; 75s is enough for slow models (provider-a 50-60s) but cuts off
# reasoning models that need 90s+ for an answer that is only "unknown".
LLM_TIMEOUT = 75
_answered_by = ""          # the provider/model that actually answered (proof in the output)


def _count(ok: int) -> None:
    """Record usage. A failed record must NOT kill the run — the live DB is used by the
    app (WAL), and a single transient lock used to raise mid-loop, so the remaining
    cards were never processed."""
    try:
        c.execute("INSERT INTO usage_daily (day, calls, ok, fail) VALUES (?,1,?,?) "
                  "ON CONFLICT(day) DO UPDATE SET calls=calls+1, ok=ok+?, fail=fail+?",
                  (now_iso[:10], ok, 1 - ok, ok, 1 - ok))
        c.commit()
    except Exception:
        try:
            c.rollback()
        except Exception:
            pass


def _one(base: str, key: str, m: str, prompt: str, system: str):
    """One attempt against one provider/model. Return (text|None, reason|None)."""
    try:
        body = json.dumps({
            "model": m, "max_tokens": 2000, "temperature": 0,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt[:3000]},
            ],
        }).encode()
        req = urllib.request.Request(base, data=body, headers={
            "Content-Type": "application/json", "Authorization": f"Bearer {key}",
            "User-Agent": "Mozilla/5.0",  # WAF'd providers reject the default python-urllib
            "Connection": "close",        # the edge hangs keep-alive without this
        })
        r = urllib.request.urlopen(req, timeout=LLM_TIMEOUT)
        data = json.loads(r.read())
        txt = (data["choices"][0]["message"].get("content") or "").strip()
        # A reasoning model can spend max_tokens thinking and return EMPTY
        # content with HTTP 200 → fail fast.
        if not txt:
            raise ValueError("empty content (reasoning used up max_tokens)")
        _count(1)
        return txt, None
    except Exception as e:  # noqa: BLE001
        _count(0)
        if isinstance(e, urllib.error.HTTPError):
            reason = f"HTTP {e.code}"
        elif isinstance(e, (TimeoutError, socket.timeout)):
            reason = "timeout"
        else:
            reason = type(e).__name__
        # The reason is recorded: `except Exception:` used to swallow it silently, so the
        # breaker rose with nobody knowing whether it was a timeout, a 429, or broken JSON.
        _errs.append(f"{base.split('/')[2]}/{m}:{reason}")
        return None, reason


def _transient(reason) -> bool:
    """Failures worth one retry: 429/5xx. Timeout is NOT retried
    (75s x2 = 150s per item just for one hanging provider)."""
    return bool(reason) and (reason == "HTTP 429" or reason.startswith("HTTP 5"))


def _model_dead(reason) -> bool:
    """404/400 = model name unknown on this provider (pulled/renamed).
    Only this case is worth trying the same provider's fallback model."""
    return reason in ("HTTP 404", "HTTP 400")


def _parse(raw: str):
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except Exception:
        return None


def ask(prompt: str, system: str, fields):
    """Find an answer that has FACTS. Return (dict|None, label).

    Order: chosen provider (llm_provider) → fallback chain. Per provider: the model
    from settings first, then that provider's fallback model. A provider answering
    "all unknown" does not stop the search — it moves to the next provider,
    because reasoning models often answer unknown for projects that clearly
    have facts. If EVERY provider says unknown, the first honest answer is used.
    """
    global _answered_by
    first_unknown = None
    for name, base, key in CHAIN:
        if _pfail.get(name, 0) >= 2:
            # This provider has already been sick 2x in this run (timeout/5xx) — trying again
            # only wastes 75s per item. Skipped until the next run.
            _errs.append(f"{name}:skipped(2x failed this run)")
            continue
        # A fallback model applies ONLY to the operator's chosen provider (they picked
        # that model for that provider). A 404 fallback provider = it can't serve
        # us → skip it, don't burn 75s on another model that isn't there either.
        _fb = [m for m in MODEL_FALLBACK.get(name, []) if m != model][:1] if name == CHAIN[0][0] else []
        models = [model] + _fb
        for idx, m in enumerate(models):
            txt, reason = _one(base, key, m, prompt, system)
            if txt is None and _transient(reason):
                time.sleep(2)
                txt, reason = _one(base, key, m, prompt, system)
            if txt is None:
                if _transient(reason) or reason == "timeout":
                    _pfail[name] = _pfail.get(name, 0) + 1
                # Dead model (404/400) = the name was pulled → try the same provider's
                # fallback model. Otherwise the provider itself is sick (timeout/5xx/
                # 429) → don't waste another 45-75s on that provider's fallback.
                if idx == 0 and not _model_dead(reason):
                    break
                continue
            j = _parse(txt)
            if j is None:
                _errs.append(f"{name}/{m}:JSON")
                continue
            enr = {k: clean(j.get(k)) for k in fields}
            label = f"{name}/{m}"
            if any(_is_fact(v) for v in enr.values()):
                _answered_by = label
                return enr, label
            if first_unknown is None:
                first_unknown = (enr, label)
            break  # this provider answered (honestly unknown) — move to the next provider
    if first_unknown:
        _answered_by = first_unknown[1]
        return first_unknown[0], first_unknown[1]
    return None, None


def clean(v) -> str:
    """Normalize an LLM value. `unknown` is KEPT (not turned into "").

    `unknown` used to become "" so "already researched, result unknown" could
    not be told apart from "never researched" — and the UI hid the
    section even though the research had run. Now the honest value is stored;
    retry still works because _blank_enrichment treats "unknown" as empty.
    """
    if not v:
        return ""
    t = str(v).strip()
    if len(t) > 100:
        # cut on a word boundary — a raw 100 chars makes the UI show "… with " / "… di"
        t = t[:100].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"
    if t.endswith("…"):
        # a dangling clause tail ("… with", "… di") is uninformative — drop the
        # incomplete conjunction/ending and keep whole sentences.
        t = re.sub(r"\s+(with|and|or|the|a|an|di|dan|atau|yang|pada|untuk|dari|ke)$", "", t.rstrip("…")).rstrip(" ,;:") + "…"
    if t.lower() in ("null", "", "…", "..."):
        return ""
    # "unknown — notes only describe ..." -> "unknown". Models often tack a
    # reason onto the word unknown; the UI only needs the marker, not an essay.
    if t.lower().startswith("unknown"):
        return "unknown"
    return t


results, had_fail = [], 0

# --- Option D phase: enrichment of WORK projects (projects.enrichment column) ---
# Take at most 2 active projects with no enrichment. Source = project url +
# workspace STATE.md/README/NOTES (local evidence, not invention). JSON shares the card
# shape + founder/investor/tge_hint (typical of the /project detail in v1).
PROJ_FIELDS = ("funding", "tokenomics", "founder", "investor", "tge_hint")
projects_todo = [
    _p for _p in c.execute(
        "SELECT id, name, url, workspace, enrichment FROM projects WHERE status='active' ORDER BY id"
    ).fetchall()
    if _blank_enrichment(_p["enrichment"], PROJ_FIELDS)
    and _tries(f"enrich_tries:proj:{_p['id']}") < ENRICH_MAX_TRIES
][:2]
for proj in projects_todo:
    if time.time() - _T0 > RUN_BUDGET_S:
        results.append(f"  ⏱ {RUN_BUDGET_S}s budget exhausted — the remaining project continues next run")
        break
    context = ""
    # NOTES.md included: many old workspaces only have NOTES.md (polyester 29 KB).
    # 800 chars/file (was 1200) so three files still fit the prompt budget.
    for fname in ("STATE.md", "README.md", "NOTES.md"):
        try:
            context += open(f"{proj['workspace']}/{fname}").read()[:800] + "\n"
        except Exception:
            pass
    if not context.strip():
        # Workspace missing/empty = no material. An LLM call would only produce a
        # paid "unknown", and with no marker it would be retried every run forever.
        _bump_tries(f"enrich_tries:proj:{proj['id']}")
        c.commit()
        results.append(f"  • [proj] {proj['name']}: workspace empty/missing — skipped (no material)")
        continue
    prompt = (
        f"Project: {proj['name']}\nURL: {proj['url'] or '(nol)'}\nCatatan kerja:\n{context}\n\n"
        "Riset project crypto ini. Pakai catatan kerja di atas DULU; kalau catatan tipis, "
        "pakai fakta publik yang umum diketahui tentang project ini (nama, URL, domain). "
        "Return STRICT JSON {funding,tokenomics,founder,investor,tge_hint} — tiap field "
        "fakta pendek, atau \"unknown\" kalau benar-benar tak tahu. JANGAN karang angka."
    )
    enr, label = ask(
        prompt,
        system=(
            "You research crypto projects. Return STRICT JSON "
            "{funding,tokenomics,founder,investor,tge_hint}. Use the supplied notes first; "
            "when they are thin, use well-known public facts about the named project/domain. "
            "Each field: a short fact, or \"unknown\" when genuinely unsure. NEVER invent numbers."
        ),
        fields=PROJ_FIELDS,
    )
    if enr is None:
        had_fail += 1
        continue
    # MERGE, don't overwrite: each run only touches one side (5 project fields
    # vs 3 card fields). UPDATE used to overwrite the whole JSON, so results
    # earned by an earlier run vanished as soon as the next run got "unknown".
    _prev = {}
    try:
        _prev = json.loads(proj["enrichment"] or "{}") or {}
    except Exception:
        _prev = {}
    for _k, _v in enr.items():
        if _is_fact(_v) or not _is_fact(_prev.get(_k)):
            _prev[_k] = _v
    c.execute("UPDATE projects SET enrichment=? WHERE id=?", (json.dumps(_prev), proj["id"]))
    got = ", ".join(f"{k}={v}" for k, v in enr.items() if _is_fact(v))
    results.append(f"  • [proj] {proj['name']}: {got or 'all unknown (honest)'}")
    if got:
        _reset_tries(f"enrich_tries:proj:{proj['id']}")
    else:
        _bump_tries(f"enrich_tries:proj:{proj['id']}")
    c.commit()  # commit per item — a cut-short run loses nothing

for card in cards:
    if time.time() - _T0 > RUN_BUDGET_S:
        results.append(f"  ⏱ {RUN_BUDGET_S}s budget exhausted — the remaining card continues next run")
        break
    links = card["links_json"] or "[]"
    prompt = (
        f"Project: {card['name']}\nLinks: {links}\nFinder message:\n{card['body'] or '(kosong)'}\n\n"
        "Kalau pesan finder tipis, pakai fakta publik yang umum diketahui tentang nama/domain project ini. "
        "Angka yang tidak kamu yakini = \"unknown\", jangan dikarang."
    )
    # CARD-specific system prompt: the call_llm default says "fact from the text",
    # but the finder message really is thin (just a link) — so every card came back
    # "unknown" even for famous projects (Genlayer, OpenSea, TAP/TRAC).
    enr, label = ask(
        prompt,
        system=(
            "You verify crypto airdrop claims. Return STRICT JSON "
            "{funding,tokenomics,x_followers}. Use the finder message first; when it is "
            "thin, use well-known public facts about the named project/domain. Each field: "
            "a short fact, or \"unknown\" when genuinely unsure. NEVER invent numbers."
        ),
        fields=CARD_FIELDS,
    )
    if enr is None:
        had_fail += 1
        continue
    c.execute("UPDATE opportunities SET enrichment=?, updated_at=? WHERE id=?", (json.dumps(enr), now_iso, card["id"]))
    got = ", ".join(f"{k}={v}" for k, v in enr.items() if _is_fact(v))
    results.append(f"  • {card['name']}: {got or 'all unknown (message carries no claims)'}")
    if got:
        _reset_tries(f"enrich_tries:{card['id']}")
    else:
        _bump_tries(f"enrich_tries:{card['id']}")
    c.commit()  # commit per item

# "nothing eligible" gate — when zero cards AND zero projects, stay silent.
if not cards and not projects_todo:
    c.commit()
    _state["ok"] = True
    sys.exit(0)

# breaker update
new_fails = fails + had_fail if had_fail else 0
c.execute("INSERT INTO settings (key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (BREAKER_KEY, str(new_fails)))
c.commit()
if had_fail and _errs:
    # The reason must stay visible — a breaker rising with no reason can't be diagnosed.
    from collections import Counter
    ringkas = ", ".join(f"{k}x{v}" for k, v in Counter(_errs).most_common(4))
    print(f"⚠ {had_fail} failed calls: {ringkas}")
if new_fails >= BREAKER_MAX:
    print(f"🚨 LLM breaker TRIP ({new_fails} fail streak) — enrichment is dead until a manual reset. Check the provider.")
    sys.exit(1)
_state["ok"] = True
if results:
    # Label = the provider/model that ACTUALLY answered, not a setting that may not be alive.
    print("🧠 LLM enrichment (" + (_answered_by or model) + "):")
    print("\n".join(results))
