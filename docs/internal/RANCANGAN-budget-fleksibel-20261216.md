# DESIGN — Flexible budget per template (16 Dec 2026)

Status: **EXECUTED 16 Dec 2026** — module `aa/budget.py` + hook + 8 tests (§10). Object:
`ealahfak/airdrop-stack-kit`, after P0 (`RANCANGAN-P0-AUDIT-20261216.md` §7, commit `21a4894`).

Kit push: **DONE** (commit `1d624e2` on `main`, CI `gate-exec` green). Still pending:
porting #1 + #4 + this budget module to the live instance `/root/projects/airdrop-agent`.

Goal: **the executor adjusts the approve/transfer amount per card itself** — the operator doesn't
type a number every time — without turning the cap into a formality.

---

## 1. Code reality (verified against file:line, not assumed)

| Fact | Evidence |
|---|---|
| Quest templates are validated against a closed key list; an unknown key = error | `agent/aa/quest/dsl.py:64` (`KNOWN_KEYS`), `:120` (`unknown keys`) |
| The runner holds the whole quest object before the browser is created | `agent/aa/quest/runner.py:682` (`run(q, ...)`), Browser at `:734` |
| One process = one quest (`aa quest run <id>`); hat-exec calls that CLI | `scripts/hat-exec.py:aa_call` |
| Every EVM approve/transfer (burner **and** WM) goes through a single choke point | `agent/aa/wallet/send.py:77` (`_precheck`), `:98` → `policy.check_token_amount` |
| The token cap is currently global per chain | `agent/aa/policy.py:311` `check_token_amount` (`max_tx_token`/`max_daily_token`) |
| Gate/park already exists and is used for risky actions | `gates.require` (raise `Gate`, exit 10) → hat-exec parks the card `needs_operator` |
| Solana doesn't go through the token cap (only native `check_value`) | `guards.py` `_sol_sync` |

Design consequence: do **not** put the logic in hat-exec (it only calls the CLI). Put it in `aa`
so a manual `aa quest run`, the approve CLI and the browser path all use the same rules.

---

## 2. Template schema (additive, optional)

```yaml
id: some-defi-quest
budget:
  token: "0x..."        # opsional; kosong = semua token yang disentuh template
  approve_max: auto     # auto | <angka unit penuh>   (default: auto)
```

- No `budget:` block → today's behaviour (chain cap), zero change for every existing template.
- `dsl.py`: `"budget"` joins `KNOWN_KEYS` + type validation (dict; keys only
  `token|approve_max`; a number ≥ 0 or the string `auto`). `daily_max`/`native_max` are deliberately
  absent: a key that is accepted but ignored is exactly the bug class the validator prevents.

## 3. Decision rules (one table, no other branches)

| Condition | Result |
|---|---|
| Template without `budget:` | chain cap (`policy.check_token_amount`) — as today |
| `budget.approve_max` a number | `min(angka, cap chain)` — the template may only **tighten** |
| `budget.approve_max: auto`, **no** baseline yet | **Gate** (park); the requested amount is recorded as a baseline candidate |
| `budget.approve_max: auto`, baseline exists, `amount ≤ baseline × 1.5` | **Auto** (no gate) |
| `budget.approve_max: auto`, `amount > baseline × 1.5` | **Gate**; if ACC'd, the baseline moves to the new amount |
| Exceeds the chain cap (`max_tx_token`/`max_daily_token`) | **Deny** — the template cannot negotiate this |
| Unlimited approval (max uint256) | **Deny** (P0 #1 rule, unchanged) |
| `budget.token` set and the tx touches another token | **Gate** (the template has no authority over that token) |
| Mainnet action | **Gate** (P0 #4 rule, unchanged) |

Principle: **a baseline is only born from a run the operator has already ACC'd.** A page can never
raise the limit by itself.

## 4. Baseline storage

`data/template_budget.json`, mode 0600, written atomically (tmp + rename):

```json
{"some-defi-quest": {"0xTOKEN": {"amount": 5.0, "decimals": 18,
                                "runs": 3, "seen_at": "2026-12-16T10:00:00Z"}}}
```

A baseline older than `budget_ttl_days` (default 30) → treated as absent → Gate once more.
Reason: prices and patterns move; an eternal baseline is a cap nobody ever reviews.

## 5. Hook points (estimated LOC)

| File | Addition | Content |
|---|---|---|
| `agent/aa/budget.py` (new) | ~110 | `activate(q)`/`clear()`, `cap_for(token)` → `(mode, value, reason)`, `observe(token, amount)`, `learn(token, amount)`, read/write the baseline JSON |
| `policy.check_token_amount` | ~10 | call `budget.effective(chain, token)` → cap = `min(chain, template)`; return the reason for the Deny/Gate message |
| `send._precheck` | ~8 | if `budget.verdict()` = `gate` → `gates.require("budget", …)`; if `auto` → carry on + `observe()` |
| `quest/runner.run` | ~4 | `budget.activate(q)` after `run_id` (line ~705), `budget.clear()` in `finally` |
| `dsl.py` | ~20 | key + validation |
| Docs | ~10 | README §4.2 + PANDUAN §12.1 (shape of the `budget` block, what `auto` means) |

Total ~160 lines + tests.

## 6. Required tests (negatives matter more than the happy path)

1. Template without `budget:` → behaviour identical to today (chain cap), no baseline file written.
2. `approve_max: auto`, empty baseline → **Gate**, no baseline **created** before ACC.
3. Baseline 5 units, ask for 5 → **auto**; ask for 8 (>1.5×) → **Gate**.
4. Baseline 5 units but chain `max_tx_token` = 2 → **Deny** (chain wins).
5. `budget.token: 0xA`, tx touches `0xB` → **Gate**.
6. Baseline from 40 days ago → **Gate** again (TTL).
7. Two approvals back to back in one run → daily spend still counted correctly.
8. Unlimited approval & mainnet stay Deny/Gate (P0 #1/#4 regression).

New suite `agent/tests/test-budget.py` (assert-based, offline; `decimals()` patched like
`test-p0-gate.py`), and `test-exec-suite.py` must stay 44/44.

## 7. Risks & mitigation

| Risk | Mitigation |
|---|---|
| First baseline ACC'd for the wrong amount → cap ends up too large | factor 1.5, 30-day TTL, and the baseline is per (template, token); never global |
| The "auto" amount gets used for a drainer | baseline only from ACC; origin still goes through `scam_check` + connect gate (P0 #3) |
| A small chain cap blocks a legitimate quest | the Deny message names the `policy.yaml` key to raise; the operator raises it knowingly |
| Two processes (cron + manual) write the baseline at once | atomic write + last-writer-wins; values only rise through ACC, so a race = an extra gate, not a bypass |
| A third-party template claims `approve_max: 999` | still `min(chain cap, angka)` → chain wins |
| Operator can't tell why a card parked | the gate summary states: template, token, requested amount, baseline, reason |

## 8. Rollout order (must not be reversed)

1. Kit: implementation + 8 tests + suite 44/44 + clean `tsc`/`bash -n`.
2. Kit: `--check` + clean copy still SIAP (budget must not change the installation).
3. Live: **#1 + #4 first** (pending, see header), then this budget module.
4. Live: **#2 (token cap) + #3 (origin/connect guard)** only get switched on once this budget
   exists — so the quest router doesn't stall on a static number.

## 9. Deliberately NOT built

- Auto-raising the cap from a page request without ACC (that hands over the keys).
- A global budget across templates (one misbehaving template would raise everyone's cap).
- Tracker UI integration (button/panel) — YAML + gate is enough; UI follows if it proves used.
- Any change to the Solana cap (there is no token cap there yet; outside P0 scope).

---

## 10. EXECUTION RESULTS (16 Dec 2026)

| Part | Realisation |
|---|---|
| `agent/aa/budget.py` (new) | 116 lines: `activate/clear/active`, `verdict()`, `learn()`, JSON baseline `data/template_budget.json` (0600, tmp+rename), 30-day TTL, factor 1.5 |
| `dsl.py` | `budget` joins `KNOWN_KEYS`; validation: dict, `token` must be 0x+40 hex, `approve_max` = `auto` or a number ≥ 0, other keys refused |
| `wallet/send.py` `_precheck` | chain cap **first** (`check_token_amount`), then `budget.verdict()`: `deny` → `Denied`, `gate` → `gates.require("budget", …)` and `budget.learn()` only after the gate is ACC'd |
| `quest/runner.py` `run()` | `budget.activate(q)` before the browser is created — reset per quest (safe for `run_daily`) |

Evidence:
- `agent/tests/test-budget.py` → **8/8 PASS** (including: no block = old behaviour & zero baseline
  files; the baseline only appears after ACC; the 1.5× limit; 40-day TTL → gate; `token` scope;
  a numeric `approve_max` refusing 3 units; baseline file 0600; `activate` resetting between quests).
- `agent/tests/test-p0-gate.py` → **9/9 PASS** (no P0 regression).
- `dsl.validate` on the 20 example templates → 0 errors; valid/invalid `budget` tested in five cases.
- `test-exec-suite.py` → 44/44 · `tsc -p tsconfig.json --noEmit` → 0 errors ·
  `scripts/audit-aa-home.sh` → `aa-home OK`.

What was NOT built, per §9: `daily_max`/`native_max` (an accepted-but-ignored key = the very bug
class the validator prevents), auto-raise from a page request, the tracker UI, and the Solana cap.
