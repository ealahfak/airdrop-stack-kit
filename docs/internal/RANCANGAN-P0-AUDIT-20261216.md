# DESIGN — P0 fixes from the 16 December 2026 audit

Status: **EXECUTED 16 Dec 2026** — Group 1 (agent) + Group 2 (kit) done, evidence in §7.
Object: `ealahfak/airdrop-stack-kit` @ `ca9336f` (241 files). Source of the findings: an external
audit from 16 Dec, which was **re-verified** against the code (not accepted as-is). Line numbers
below = actual positions at `ca9336f`.

How to work through it: group 1 → group 2 → negative tests → suite 44/44 → clean install → push.
Never mix group 1 and group 2 in one verification step: if the suite goes red, the cause has
to be obvious.

---

## 0. What is ALREADY done (don't redo it)

| Item | Evidence |
|---|---|
| 20 quest templates restored, clean | `agent/config/quests/*.yaml` + README; 20/20 `aa quest validate` → `valid:true` |
| `exec_lock` missing in a fresh DB | `scripts/hat-exec.py` `INSERT OR IGNORE` before claiming the lock |
| `setup.sh` fills empty `HAT_*` keys | `aa status` in a clean copy: `aa_mode=balanced`, `wallet_mode=internal` |
| Default DB relative → absolute | `scripts/hat-exec.py`/`scripts/hat_common.py` use `_REPO/data/airdrop.db` |
| Orphaned references to `agents/`, `AGENTS.md`, `SKILL.md` | removed from `agent/README.md`, `agent/docs/GUIDE.md` |
| Host brand on public surfaces | `/api/health` = `airdrop-tracker`; manifest/title/login neutral |
| systemd unit hardcoded in `agent/aa/gates.py` | `AA_TRACKER_UNIT` (default `airdrop-tracker`) |
| Proof route traversal | **safe** (basename + `.png` regex + prefix check) |

---

## 1. Group 1 — agent: funds & gates (P0 #1–#4)

### 1.1 `agent/aa/wallet/send.py` — unlimited approval

- `:195` `amount = 2 ** 256 - 1` when `amount=None`; `:127` only `log.info("... (allowed,
  flagged)")`. Contradicts the `agent/aa/policy.py` docstring, which implies a refusal.
- `:26,52,69` `setApprovalForAll` is decoded but gets no special handling.
- `policy.check_value()` (policy.py:98–115) only caps **native value + gas**; an ERC20
  transfer/approve (`value_wei=0`) has no token-amount limit at all.

Plan:
1. `approve(amount=None)` → **raise `Denied`** with a clear message. Explicit bypass:
   `AA_ALLOW_UNLIMITED_APPROVAL=1` (per-run, recorded as an `approval` event).
2. `setApprovalForAll(approved=true)` → requires a gate (`gates.require("approval", ...)`) and is
   refused by default when `AA_ALLOW_OPERATOR_APPROVAL != "1"`.
3. Token cap: `policy.check_token_amount(chain, token, amount, wallet)` + new settings
   `max_tx_token` / `max_daily_token` (default: `max_tx_token = 10**decimals` at degree 0 → 1 full
   unit; document how to raise it). Computed from `db.spent_today(chain, wallet, token)`.
4. `send_erc20`/`approve` call that cap before signing.

Required negative tests:
- `approve(amount=None)` → `Denied` (no bypass).
- `approve(amount=None)` + `AA_ALLOW_UNLIMITED_APPROVAL=1` → passes, event present.
- ERC20 transfer > `max_tx_token` → `Denied`.

### 1.2 `agent/aa/browser/guards.py` — truncated payload hash

- `:275` (EVM) and `:463` (Solana) build the gate payload with `data[:4000]` /
  `base64(...)[:4000]`, then `gates._hash(payload)` (gates.py:21) hashes the **truncated copy**.
  Two txs that match in their first 4000 characters = the same approval.

Plan:
1. Drop `[:4000]` from the payload being hashed. Full payload; truncation stays only in the
   **summary** (`summary`/`gates.create` text) so the Telegram message doesn't grow.
2. Add `data_len` + `data_sha256` fields to the payload for tracing, and show them in the summary.

Required negative tests:
- two payloads whose `data` matches in the first 4000 chars and differs after → `_hash` differs,
  the first gate does not approve the second.

### 1.3 `agent/aa/browser/guards.py` — `eth_sendTransaction` with no origin/connect/scam check

- `:261–287`: this branch does **not** call `self._guard(origin)` or
  `_needs_connect_gate`, while `personal_sign` (:124) and typed-data (:239) do.
- `:277-278` `policy.needs_gate("tx", ..., contract_ok=True)` hardcoded → a testnet tx in balanced
  is automatic, no gate (policy.py:284–290).

Plan:
1. Call `v = self._guard(origin)` + `_needs_connect_gate(origin, v)` at the top of the branch.
2. `contract_ok` = the real result: `policy.allowlisted_contract(chain, to)` (testnet + allowlisted
   contract = auto; anything else gates).
3. `_log(kind="tx", origin=origin)` so there's a per-origin trace.

Required negative tests:
- drainer origin (`scam_check=bad`) + `eth_sendTransaction` → `Denied`.
- testnet tx to a contract **not** on the allowlist → `Gate` (not auto).
- testnet tx to an allowlisted contract → auto (as it works today) + `_log` records the origin.

### 1.4 `agent/aa/policy.py` — `needs_gate` & the `mati` gate-off

- `:264-265` `if sc == "mati": return False, []` is evaluated before the mainnet branch, while the
  docstring `:251-258` states "mainnet SELALU gate, tanpa jalur bypass".
- `AA_GATE_OFF_ENABLE` is read from the calling process env (no trace).

Plan:
1. Move the mainnet/deploy-mainnet/risky-permit evaluation **before** `sc == "mati"`.
   `mati` only removes the gate for **non-mainnet** actions.
2. `AA_GATE_OFF_ENABLE` stays a requirement, but every time `mati` is used on an action that needs
   a gate → write a `gate_scope` event to the DB (audit trail) and send a notice once a day.
3. Update the `agent/aa/policy.py` docstring so it matches the behaviour.

Required negative tests:
- `AA_GATE_SCOPE=mati` + `tx mainnet` → **still** `True`.
- `AA_GATE_SCOPE=mati` + `tx testnet` → `False`.
- `AA_GATE_SCOPE=mati` without `AA_GATE_OFF_ENABLE=1` → still gates (mati not active).

---

## 2. Group 2 — kit: installation (P0 #5–#11)

### 2.1 `setup.sh` + `.env.example` — default secrets
`.env.example:2-3` `APP_PIN=123456`, `CRON_TOKEN=change-me-...`; `setup.sh:70` copies them as-is;
`--check` doesn't refuse them.
- Setup **generates** `APP_PIN` (6 digits) and `CRON_TOKEN` (`openssl rand -hex 32`) while copying.
- `--check` **fails** when the values are still the examples, or when the permissions on
  `.env.local`/`data/airdrop.db` aren't `600`.
- `chmod 600` on `.env.local`, `data/airdrop.db`, `data/aa-home/.env` (and `data/` = 700).

### 2.2 `scripts/hat-exec.py:526` — `AA_WALLET_MODE` forced to `wm`
Setup writes `AA_WALLET_MODE=internal`, but hat-exec does `env.setdefault(..., "wm")` and the process
env wins → the kit wallet path fails closed.
- Read the value from `AA_HOME/.env` (`AA_WALLET_MODE` / `AIRDROP_HOME`), respect `os.environ` when
  it's already set; do **not** default to `wm`. Empty in both → `internal` (kit without a
  wrapper).

### 2.3 `scripts/hat-validate.py:37` — quest dir points at the old home
`QUEST_DIR` defaults to `HOME/.airdrop-agent/quests` and ignores `HAT_AA_HOME`.
- `HAT_QUEST_DIR` → `HAT_AA_HOME/quests` → `HOME/.airdrop-agent/quests` (in that order).
- `scripts/audit-aa-home.sh` upgraded: not a grep, but running Python that actually
  resolves the effective value and compares it with `HAT_AA_HOME` (fails on a mismatch).

### 2.4 `src/lib/bot.ts` — bot points at the wrong agent
`:54-55` `AA_BIN`/`AA_CWD` default to `aa` / `./vendor/airdrop-agent`; `:62` no `AIRDROP_HOME`.
`:171` spawns `./scripts/hat-exec-gated.sh` with `cwd: "./scripts"` → double path.
- Use `HAT_AA_BIN` / `HAT_AA_CWD`, set `AIRDROP_HOME=HAT_AA_HOME` in the child env.
- `triggerHatExec()`: `path.join(repoRoot, "scripts", "hat-exec-gated.sh")`, `cwd: repoRoot`.
- Empty env: reply with an honest message ("agent belum dikonfigurasi"), not a spawn that fails
  silently.

### 2.5 `src/lib/tgUser.ts` + setup — userbot session in plaintext
`:17,37` the Telethon session is stored in the `settings` table (`tg_user_session`) as-is.
- Move it to `data/tg-session.enc` (0600), AES-256-GCM encrypted with a key derived from
  `sha256(CRON_TOKEN)` (no new secret to keep).
- Migration: when the old row exists → move it, then delete the row.
- Setup/`--check`: `chmod 600` that file (and the DB), `data/` = 700.

### 2.6 `agent/templates/systemd/airdrop-agent.service:9`
`Environment=AIRDROP_HOME=__HOME__/.airdrop-agent` → `data/aa-home`.
- Placeholder `__AA_HOME__`, filled by `install.sh --service` (or documented by hand in the README).

### 2.7 `agent/config/autopilot.yaml:2`
`enabled: true` + every module active → the kit can run on its own without the operator choosing.
- `enabled: false`; modules stay as they are (how to switch them on is in README §5 +
  PANDUAN §14). Tracker on standby, so autopilot on standby too.

---

## 3. Execution order & gates

1. Group 1 (agent) → negative tests 1.1–1.4 → `HAT_LESSON=0 python3 scripts/test-exec-suite.py`
   (44/44).
2. Group 2 (kit) → `./setup.sh` in a clean copy → `--check` (including the refusal of default
   secrets) → `aa doctor` → suite 44/44.
3. Audit back: `git grep` for secret patterns (identity/token/path scan) + doc check (links,
   numbers, env) → manual CI on GitHub.
4. Only then push (one clean commit, force to `main`).

Stop gates: red suite, a negative test that doesn't refuse, or `--check` accepting the default
secrets → **not** pushed.

## 4. Definition of done

- 44/44 suite green in the clean copy produced by `./setup.sh`.
- 3 negative tests for P0 #1–#4 pass (refuse/gate as planned).
- `./setup.sh --check` red when `APP_PIN`/`CRON_TOKEN` are still the examples.
- Install from the public clone: `aa_status` balanced/internal, wallet runs without `wm`.
- Personal scan: zero hits; docs consistent (no host numbers).
- GitHub CI green on the published commit.

## 5. Deliberately NOT done now (backlog)

The **verified** P1 items (12): gate TTL/attempt limit, `vault._path` traversal, `aa/mode`
UPDATE without INSERT, `scripts/hat-poll.sh` port 3112 + token in argv, `src/lib/workspace.ts`
`templates/_template` missing, `.gitignore` doesn't cover `.env`/`*.key`/`*.pem`, `install.sh
--full` no-op, `foreign_keys` off, `latest_proof` global fallback, `proof_qa` fail-open,
`eth_abi` not declared, `check_page`/`_http_ok` SSRF.
The rest (26 P1 items + all of P2) is unverified — it goes to the backlog with status "belum
diverifikasi", not "benar".

## 6. Risks

- The gate changes (#1.3, #1.4) make some flows that used to run automatically stop at a gate —
  that's **intended**, but it must be noted in README/PANDUAN as a behaviour change.
- A conservative default token cap can block a large approve (a DEX router, say). Document how to
  raise it per chain.
- The userbot session migration (#2.5) deletes the old row: a failure halfway through means the
  session has to log in again.

---

## 7. EXECUTION RESULTS (16 Dec 2026)

| Item | Change | Evidence |
|---|---|---|
| 1.1 | `agent/aa/wallet/send.py`: `_precheck()` — max uint256 approve refused (`AA_ALLOW_UNLIMITED_APPROVAL=1` = bypass + `approval` event); `setApprovalForAll(true)` requires `AA_ALLOW_OPERATOR_APPROVAL=1` + gate; new `policy.check_token_amount()` (`max_tx_token`/`max_daily_token`, default 1/10 unit) called before the RPC | negative test 1.1 (3 cases) passes |
| 1.2 | `gates.with_data()`: calldata INTACT + `data_len`/`data_sha256`; `[:4000]` removed from the EVM & Solana payloads | two payloads with different tails → different `_hash` |
| 1.3 | `guards.py` `eth_sendTransaction`: `_guard(origin)` + `_needs_connect_gate` + a real `contract_ok` + `_log(kind="tx")` | negative test 1.3 (drainer / gate / allowlist) passes |
| 1.4 | `policy.needs_gate`: mainnet evaluated before the `mati` scope; `_note_gate_off()` writes a `gate_scope` event + notice 1×/day; docstring updated | negative test 1.4 passes |
| 2.1 | `setup.sh` randomises `APP_PIN`/`CRON_TOKEN` while copying `.env.example`; `--check` refuses example values + permissions ≠600 (`.env.local`, `data/airdrop.db`, `data/aa-home/.env`, `data/`=700) | `--check` SIAP; forced to example+644 → 3 `✗` lines + BELUM SIAP |
| 2.2 | `hat-exec.py` reads `AA_WALLET_MODE` from env → `AA_HOME/.env` → default `internal` | stub aa: `internal` from the file; `AA_WALLET_MODE=wm` in env wins |
| 2.3 | `hat-validate.py` `_quest_dir()` + `--quest-dir` flag; `audit-aa-home.sh` tests behaviour (not grep) + bans `setdefault("AA_WALLET_MODE")` | `audit-aa-home.sh` → `aa-home OK` |
| 2.4 | `bot.ts`: `HAT_AA_BIN`/`HAT_AA_CWD`/`HAT_AA_HOME`, child env `AIRDROP_HOME`, honest message when empty; `triggerHatExec()` absolute path + repo cwd | `tsc -p tsconfig.json --noEmit` = 0 errors |
| 2.5 | `tgUser.ts`: session in `data/tg-session.enc` (AES-256-GCM, key sha256(CRON_TOKEN), 0600) + migration of the old row; `.gitignore` covers that file | real roundtrip: 44 B file mode 600, decrypt matches, no plaintext anywhere |
| 2.6 | systemd/launchd template `__AA_HOME__`; `install.sh` fills it from `AIRDROP_HOME` | sed probe: `Environment=AIRDROP_HOME=/opt/aa-home-probe` |
| 2.7 | `agent/config/autopilot.yaml`: `enabled: false`; README §4.2/§9 + PANDUAN §9.3/§14 updated | `aa doctor` 27/27 OK |

Verification: `agent/tests/test-p0-gate.py` 9/9 · `test-exec-suite.py` 44/44 (working clone AND the
clean copy from `setup.sh`) · `./setup.sh` rc=0 · `./setup.sh --check` SIAP · `tsc --noEmit` 0 errors ·
`bash -n` on 3 scripts OK. Not pushed yet (waiting on operator ACC).

**Status 16 Dec:** pushing the kit + porting #1/#4 to the live instance is **ON HOLD** by operator
order; where the work goes next is in `RANCANGAN-budget-fleksibel-20261216.md`.
