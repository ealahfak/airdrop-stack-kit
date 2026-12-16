# COMPLETE GUIDE — Airdrop Tracker + Airdrop Agent

One repo, two components that talk to each other: the **tracker** (Next.js, the brain and
the workbench) and the **`aa` agent** (Python + Playwright, the hands that execute). This document
covers both down to command level: what they do, how to use them, every mode, every env var, the
status flow, the failure points that really happen.

Install and verification live in [`README.md`](README.md). This document explains **why**, and
**what each button means**.

---

## 0. Component map

```
Telegram (channel / grup)
        │  pesan + link
        ▼
┌──────────────────────────── tracker (Next.js, :3000) ────────────────────────────┐
│  hat-poll.sh ─► /api/cron/poll ─► screen.ts (heuristics, no LLM)                 │
│                                        │ passed                               │
│                                        ▼                                      │
│                                  opportunities (status=new)                     │
│  hat-research / hat-probe / hat-enrich ─► research, form probe, enrich          │
│                                        │                                      │
│  card worked (UI) ─► project + workspace + template YAML (via LLM builder)       │
│                                        │                                      │
│  🧪 Validate (hat-validate.py) ─► verdict ready | needs_operator | blocked      │
│                                        │ ready                                │
│  🚀 queued (status=acc) ─► hat-exec-gated.sh ─► hat-exec.py                     │
└────────────────────────────────────────┼────────────────────────────────────────┘
                                         │  $HAT_AA_BIN quest run <id> --identity <label>
                                         ▼
┌──────────────────────────── agent aa (Python + browser) ─────────────────────────┐
│  aa/cli.py ─► quest/runner.py ─► browser/engine.py (Chromium | Camoufox)         │
│                                ├─► browser/guards.py  (connect/chain/origin gate)│
│                                ├─► wm_bridge.py        (wallet: WM | vault aa)   │
│                                ├─► browser/captcha.py  (Turnstile/hCaptcha)      │
│                                └─► steps/*.py          (custom step)             │
│  output: verdict + proof screenshot ─► tracker: exec_runs / exec_steps           │
└──────────────────────────────────────────────────────────────────────────────────┘
```

Two databases, two owners:

| Database | Owner | Contents |
|---|---|---|
| `data/airdrop.db` | tracker | opportunities, cards, settings, exec_runs, tasks, messages |
| `data/aa-home/data/state.sqlite3` | agent | identity, wallet, quest cache, agent runs |

The link between them is the `HAT_AA_*` env vars in `.env.local` (see §2.1).

---

## 1. Install & prove it

```bash
git clone https://github.com/ealahfak/airdrop-stack-kit.git airdrop
cd airdrop
./setup.sh              # npm ci → npm run build → agent/install.sh → aa init → .env.local
./setup.sh --check      # verify only, changes nothing
```

`setup.sh` also writes `AA_WALLET_MODE=internal` to `data/aa-home/.env` when
`vendor/wallet-management` is missing — without that, the default wallet path (`wm`) refuses to run
(fail-closed, not a silent fallback).

Minimum proof before you use it:

```bash
npm start &                                   # tracker
curl -s localhost:3000/api/health             # → {"ok":true,...}
agent/.venv/bin/aa doctor                    # komponen agent
HAT_GATE_ONLY=1 ./scripts/hat-exec-gated.sh   # → "GATE OK — mode uji ..."
```

Those last three lines matter: `aa doctor` checks Python/browser/wallet/RPC, and
`HAT_GATE_ONLY=1` runs the **44-case suite** without executing a card.

---

## 2. Configuration

### 2.1 Tracker — `.env.local`

| Variable | Required | Purpose |
|---|---|---|
| `APP_PIN` | yes | UI login PIN. Cookie `at_auth` = `sha256("at:<pin>:<epoch>")`. Change the PIN and every old cookie dies. `setup.sh` fills 6 random digits |
| `CRON_TOKEN` | yes | Bearer for `/api/cron/*` (poll, event, log, retention). `setup.sh` fills 32 random hex |
| `TELEGRAM_BOT_TOKEN` | yes | the bot that reads channels and sends notifications |
| `TELEGRAM_CHAT_ID` | yes | notification target (group/channel) |
| `TELEGRAM_THREAD_ID` | no | topic id when the target is a forum |
| `TELEGRAM_ALLOWED_ID` | no | restrict bot commands to one user id |
| `HAT_AA_BIN` | yes | `<abs>/agent/.venv/bin/aa` |
| `HAT_AA_CWD` | yes | `<abs>/agent` (cwd when aa is called) |
| `HAT_AA_HOME` | yes | `<abs>/data/aa-home` (= the agent's `AIRDROP_HOME`) |
| `HAT_AA_CF_BIN` | no | python `.venv-cf` for the Camoufox engine |
| `HAT_DB` | no | override the DB path (default `data/airdrop.db`) |
| `TG_API_ID` / `TG_API_HASH` | no | Telegram userbot (archive of old messages) |

### 2.2 Agent — `data/aa-home/.env`

Grouped; everything is optional except the first three.

**Gate & reports**

| Variable | Default | Purpose |
|---|---|---|
| `TG_REPORT_BOT_TOKEN` | — | bot that sends the gate code. **Must match** the tracker's `TELEGRAM_BOT_TOKEN` |
| `TG_OWNER_USER_ID` | — | DM target for the gate code |
| `GATE_VIA_REPORT` | `1` | `1` = the code goes through the tracker bot, `0` = through an alternative report bot |
| `AA_GATE_SCOPE` | `mainnet` | `mainnet` \| `semua` \| `mati` — see §9.3 |
| `AA_GATE_OFF_ENABLE` | — | `1` = allow `mati` to actually switch the gate off |

**Wallet**

| Variable | Default | Purpose |
|---|---|---|
| `AA_WALLET_MODE` | `wm` | `wm` (Foundry keystore via wrapper) \| `internal`/`aa`/`vault` (aa vault) \| `off` |
| `AA_WM_LABEL` | — | wrapper wallet label for EVM |
| `AA_WM_SOL_LABEL` | — | wrapper wallet label for Solana |
| `VAULT_PASSWORD` | created by `aa init` | aa vault password (in internal mode) |

**Browser**

| Variable | Default | Purpose |
|---|---|---|
| `AA_BROWSER_ENGINE` | `chromium` | `chromium` \| `camoufox` |
| `BROWSER_HEADLESS` | `1` | `0` = show the window (needs Xvfb on a server) |
| `BROWSER_SEPARATE_PROFILES` | `0` | `1` = separate profile per module (default: one `main` profile so logins carry over) |
| `BROWSER_PROXY` | — | single proxy for both engines; a dead proxy = launch failure (not a silent run without one) |
| `BROWSER_PROFILE` | `main` | profile name |
| `BROWSER_NAV_TIMEOUT_MS` / `BROWSER_TIMEOUT_MS` | internal | navigation/action timeout |

**Captcha**

| Variable | Purpose |
|---|---|
| `CAPTCHA_PROVIDER` | `2captcha` \| `anticaptcha` \| `sctg` — bring your own key; leave empty and captcha cards park |
| `CAPTCHA_API_KEY` | provider key (only the paid solvers need one) |
| `CAPTCHA_BASE_URL` / `CAPTCHA_BASE_2CAP` | override the solver endpoint |
| `CAPTCHA_ALLOW_HCAPTCHA` | allow hCaptcha (default: refuse when the solver can't handle images) |

**Social & email**

| Variable | Purpose |
|---|---|
| `IMAP_HOST` / `IMAP_PORT` / `IMAP_USER` / `IMAP_PASSWORD` | `aa email otp` / `aa email link` |
| `X_BEARER_TOKEN` | `aa x search/timeline` |
| `DISCORD_USER_TOKEN` | `aa dc *` |
| `TG_API_ID` / `TG_API_HASH` / `TG_DEVICE` | `aa tg *` |
| `TG_MIN_DELAY` / `TG_MAX_FLOOD_WAIT` | anti-flood delay |
| `SESSION_AUTOSAVE` / `SESSION_RESTORE` | save/restore storage state between runs |
| `RADAR_LLM_*` / `GRIND_LLM_*` | model for radar scoring & discord grind |

**Ops/tests**

| Variable | Purpose |
|---|---|
| `AA_MODE` | `safe` \| `balanced` \| `turbo` (same as `aa mode`) |
| `AA_PROGRESS_DISABLE` / `AA_PROGRESS_DIR` | turn off / set the run progress directory |
| `LLM_MOCK=1` | disable LLM calls in the agent (offline test) |
| `LOG_LEVEL` | `INFO` default |
| `FOUNDRY_BIN` | path to `forge`/`cast` when it isn't on PATH |
| `AA_CHAINS_HELPER` | override the chains module |
| `AA_BROWSER_LOCK` / `_WAIT` / `_DEBUG` | profile lock across processes (§10.6) |

### 2.3 Chains & RPC

`agent/config/policy.yaml` is the source of truth: the chain list, default RPCs, amount caps per
mode, `allow_mainnet`.

| Chain | id | testnet | RPC env override |
|---|---|---|---|
| `sepolia` | 11155111 | yes | `RPC_SEPOLIA` |
| `base-sepolia` | 84532 | yes | `RPC_BASE_SEPOLIA` |
| `arbitrum-sepolia` | 421614 | yes | `RPC_ARB_SEPOLIA` |
| `optimism-sepolia` | 11155420 | yes | `RPC_OP_SEPOLIA` |
| `monad-testnet` | 10143 | yes | `RPC_MONAD_TESTNET` |
| `solana-devnet` | — | yes | (see policy) |
| `base` | 8453 | no | — |
| `arbitrum` | 42161 | no | — |
| `solana` | — | no | — |

`aa` refuses tx/deploy/faucet to a chain that isn't registered, or one with `allow_mainnet: false`.
Native caps, balanced mode as the example: `max_tx_native` 0.05 · `max_daily_native` 0.4 ·
`max_gas_native` 0.005–0.01. `turbo` raises the caps (0.1 / 1.0 / 0.02) — still bounded.

---

## 3. Tracker — data flow

```
messages ──screen.ts(heuristik)──► opportunities ──riset/probe/enrich──► kartu
                                       │                                   │
                                  screen_rejects                      exec_runs
```

1. **Capture** — `hat-poll.sh` (or the userbot) pulls new messages from the monitored chats,
   storing `messages` + links.
2. **Filter** — `src/lib/screen.ts`: heuristics with no LLM — junk-name gate, `digest` gate
   (daily recap), `news` gate (blog articles), blocked TLDs, link dedup.
3. **Opportunity** — what passes becomes a row in `opportunities` with a `tier` (S/A/B/C) and `status=new`.
4. **Research** — the `hat-research` / `hat-probe` / `hat-enrich` jobs add a verdict, a form
   classification (wallet / form / dead / blocked), and a summary.
5. **Card** — the operator works it: the system creates a project + workspace folder
   (`/…/airdrop/<slug>`) + quest template YAML (LLM builder, with a probe screenshot).
6. **Validation** — `hat-validate.py` scores the template without opening a browser against mainnet.
7. **Execution** — an `acc` card is run by `hat-exec.py` through `aa quest run`.

---

## 4. Tracker modes

Four axes, keep them apart:

### 4.1 `agent_mode` — who drives execution

| Mode | Meaning | Concrete effect |
|---|---|---|
| `off` | fully off | `hat-exec` never runs, `aa-autopilot` never runs |
| `standby` | safe default | same as `off`; the UI shows `🔒 Mode Standby` |
| `semi` | a human picks the cards | `exec_enabled=1`, `hat-exec-gated.sh` executes cards with status `acc` |
| `auto` | the agent picks for itself | `exec_enabled=0` (semi is locked out), `aa-autopilot.sh` runs instead: `aa autopilot tick` |

Switching `semi ⇄ auto` is atomic and mutually locking (`UPDATE … WHERE value=<lama>`), and
`auto` is **rejected with 409** when `aa mode` = `turbo` or the mode can't be read (what's accepted: `balanced`, `safe`).

### 4.2 `driver` — where auto cards come from

| Value | Meaning |
|---|---|
| `gate_scanner` | poll + `screen.ts` on the monitored chats (the classic path) |
| `radar` | `aa radar scan` (source = `radar_sources`, tracker chats included) |

The point is **no double scanning**. When `driver=radar`, poll does not re-filter chats that are
already in `radar_sources`.

### 4.3 Queue lanes

| Lane | Contents | Quota |
|---|---|---|
| `card` | new cards (one-shot) | capped by `exec_daily_max` (default 5/day) |
| `daily` | recurring routine (check-in, claim) | no quota; always goes first |

A `daily` card that hits cooldown is skipped, not counted as a failure.

### 4.4 Other settings that change behavior

| Key | Default | Meaning |
|---|---|---|
| `exec_identity` | — | the aa identity the executor uses (the `aa` namespace, not the wallet label) |
| `exec_daily_max` | `5` | `card` lane quota per day |
| `exec_fail_streak` | `0` | ≥3 → the executor parks (exits quietly). Resets on its own after 2 hours, or manually to `0` |
| `exec_lock` | — | execution lock (one run at a time) |
| `auto_autoapprove` | `1` | auto mode may approve cards on its own |
| `research_queue` | — | research queue |
| `aa_gate_scope` | `mainnet` | mirror of `AA_GATE_SCOPE` that the UI reads |
| `llm_enabled` | `1` | global LLM switch |
| `llm_provider` / `llm_model` | — | provider & model for builder/enrich/eval |
| `llm_func_screen` | `0` | LLM rescue for messages the heuristics rejected |

---

## 5. Card status & what each button means

```
new ──riset──► (researching) ──► valid ──► acc ──► running ──► done
 │                                  │                 └──► failed
 │                                  └──► needs_operator  (captcha/OTP/manual)
 └──► done (dibuang)                              └──► skip (cooldown, dilewati)
```

| Status | Meaning | Reasonable action |
|---|---|---|
| `new` | not worked yet | open it, read it, work it |
| `valid` | template passed validation | press queue |
| `needs_operator` | needs a human hand (image captcha, OTP) | finish it manually, then re-run |
| `acc` | queued for the executor | wait for `hat-exec` |
| `running` | being executed | leave it alone |
| `done` | finished, or retired by the operator | archive |
| `failed` | it failed; the reason is in `exec_runs.reason` | read the log, fix the template, 🔁 Rewrite |
| `skip` | skipped (cooldown/quota) | normal, not an error |

The buttons that matter in the UI:

- **🚀 Auto** — run validation automatically → `valid`
- **🧪 Validasi** — agent sub-tab; `POST /api/exec/validate {action:"run"}`
- **🤖 Buat template** — the LLM builder writes YAML from the target page
- **🔁 Rewrite** — the builder rewrites the template (atomic: backup + restore on failure)
- **Masuk antrean** — `valid` → `acc`
- **✕ Batal** (`daily` lane) — **retire** the card (`done`, outcome "dihentikan operator"); the `card` lane sends it back to `new`

---

## 6. Tracker API

Two auth paths:

- **cookie `at_auth`** — the UI. Value = the first 16 bytes of `sha256("at:<APP_PIN>:<epoch>")` → **32 hex**
  (with no `data/auth-epoch` file = the old form `sha256("at:<PIN>")`). `POST /api/auth/revoke`
  bumps the epoch so every old cookie dies.
- **`Authorization: Bearer *** — cron (`/api/cron/*`).

| Endpoint | Purpose |
|---|---|
| `POST /api/login` | exchange a PIN → cookie |
| `POST /api/auth/revoke` | kill every old session |
| `GET /api/health` | status + screen/exec gate summary (public) |
| `GET/POST /api/opportunities`, `…/[id]`, `…/[id]/context` | card list/detail/context |
| `GET /api/projects`, `/api/projects/detail` | projects & workspaces |
| `GET/POST /api/tasks/[id]`, `/api/tasks/toggle` | daily tasks |
| `POST /api/cron/poll` | pull + filter messages |
| `POST /api/cron/event`, `/log`, `/log-task` | record events/tasks from cron |
| `POST /api/cron/retensi` | prune old data |
| `GET /api/exec/status`, `/runs` | executor status & history |
| `POST /api/exec/queue` | put a card in the queue |
| `POST /api/exec/run-now` | run now (same script as cron) |
| `POST /api/exec/validate` | run the validator (`action=run`) / read the verdict |
| `POST /api/exec/research` | queue research |
| `GET /api/exec/proof/[file]` | open a proof screenshot (inside `proofs/`) |
| `GET/POST /api/settings/llm`, `/llm-test`, `/llm-run`, `/gate`, `/aa-llm-test` | settings & tests |
| `GET/POST /api/aa/status`, `/mode`, `/driver`, `/radar`, `/tick`, `/autopilot`, `/autoapprove` | the bridge to the agent |
| `GET /api/aa-daily` | list of recurring `daily` cards |
| `POST /api/updates`, `/api/monitored-chats`, `/api/telegram/test` | bot operations |
| `POST /api/tg-user/*` | userbot (login, dialogs, archive) |

Example:

```bash
# cron poll
curl -sS -X POST localhost:3000/api/cron/poll -H "Authorization: Bearer $CRON_TOKEN"

# status eksekutor (cookie)
curl -sS localhost:3000/api/exec/status -H "Cookie: at_auth=$COOKIE"

# validasi satu kartu
curl -sS -X POST localhost:3000/api/exec/validate \
  -H "Cookie: at_auth=$COOKIE" -H 'content-type: application/json' \
  -d '{"action":"run","id":123}'
```

---

## 7. Tracker script catalog (`scripts/`)

All one-shot, and they have to be idempotent.

**Pipeline**
`hat-poll.sh` polls messages → `hat-exec-gated.sh` gate (md5 + 44-case suite) → `hat-exec.py` executor →
`hat-validate.py` template validator → `hat-build-template.py` YAML builder (LLM) →
`hat-prestate.py` terminal-page detection ("sudah diklaim").

**Research & scoring**
`hat-research.py` deep research on a card · `hat-probe.py` form/wallet/dead/blocked classification ·
`hat-enrich.py` card enrichment · `hat-eval.py` tier scoring · `hat-missions.py` small missions ·
`hat-screen-llm.py` LLM rescue for messages the heuristics rejected.

**Sync & maintenance**
`hat-updates.py` check for updates · `hat-retensi.sh` + `src/lib/retensi.ts` · `prune-proofs.py` ·
`hat-backup.sh` · `aa-sync-runs.py` (pull autopilot results into cards) · `aa-autopilot.sh`
(triggers `aa autopilot tick` in `auto` mode) · `hat-aa-env-sync.py` (write UI settings to the
agent's `.env`).

**Gate & audit**
`audit-aa-home.sh` (static: forbid a hardcoded `~/.airdrop-agent` in `src/` outside the helper, plus
test the resolved `AA_HOME`/`AA_BIN` values) · `test-aa-home-http.sh` (behavior: the server is started
with a temporary `HAT_AA_HOME`, and `/api/aa/status` must report numbers from that home).

**LLM**
`provider_chain.py` (preference → fallback, used by every LLM script) · `hat-llm-models.py`
(list the provider's models) · `llm-probe.py` / `aa-llm-probe.py` (test every LLM function).

**Utilities**
`hat_common.py` (shared helpers) · `hat-lesson.py` (save run lessons) ·
`gate-screen-regression.ts` (screener regression) · `test-exec-suite.py` (**44-case suite** — the
mandatory gate before execution).

A schedule that has proven sufficient (cron, UTC):

```
*/5  * * * * cd <abs> && ./scripts/hat-poll.sh
*/15 * * * * cd <abs> && ./scripts/hat-exec-gated.sh
*/15 * * * * cd <abs> && ./scripts/aa-autopilot.sh        # hanya relevan saat mode auto
5    1 * * * cd <abs> && python3 scripts/hat-digest.py
0    1 * * * cd <abs> && python3 scripts/hat-research.py
0 */2 * * * cd <abs> && python3 scripts/hat-probe.py
0    3 * * * cd <abs> && ./scripts/hat-retensi.sh
```

The rule: a script run by cron **must be a real file**, not a symlink into the repo — cron
refuses a path that resolves outside the script directory.

---

## 8. The `aa` agent — basics

```bash
export AIRDROP_HOME=<abs>/data/aa-home
agent/.venv/bin/aa doctor        # kesehatan komponen
agent/.venv/bin/aa status        # ringkas: mode, gate, identity
agent/.venv/bin/aa version
```

`aa doctor` separates **must-fail** from **intentionally inactive** (a token-solver captcha is
marked optional and still returns `exit 0`).

### 8.1 Agent mode (`aa mode`)

The mode controls **when a gate appears**, not the amount (caps still apply):

| Mode | Behavior |
|---|---|
| `safe` | an approval code for **every** connect/sign/tx/deploy |
| `balanced` (default) | testnet within the cap = automatic; mainnet + permit + unknown contract = gate |
| `turbo` | everything within the cap = automatic (hard blocks stay: `allow_mainnet`, `scam_check`, caps) |

`aa mode` with no argument = read; `aa mode turbo` = set. A tracker in `auto` refuses to activate when
the agent mode is `turbo` (or unreadable) — autopilot only runs in `balanced`/`safe`.

### 8.2 Kill switch

```bash
aa kill "alasan"   # hentikan semua aksi agent
aa unkill
```

### 8.3 Domain allowlist

```bash
aa allow add example.com
aa allow list
aa allow rm example.com
```

Actions against a domain outside the allowlist are rejected before the browser opens.

---

## 9. Gates & operator approval

### 9.1 When a gate appears

`policy.needs_gate(action)` is called before a risky action: `permit`, `tx`, `deploy`,
`faucet`, certain `sign`s — depending on `AA_GATE_SCOPE`.

### 9.2 The 6-character code flow

1. the agent creates a gate (stores `sha256(kode)`; the plaintext can't be recovered)
2. the code goes to the operator: tracker bot DM (`GATE_VIA_REPORT=1`)
3. the operator replies `approve <id> <KODE>` to the tracker bot
4. tracker → `aa gate approve <id> <KODE>`
5. the gate opens; it expires on its own (`aa gate expire`)

```bash
aa gate list          # daftar gate
aa gate get 74        # detail
aa gate resend 74     # kirim ulang kode (kode lama mati)
aa gate reject 74
aa gate poll          # tarik balasan Telegram
```

### 9.3 `AA_GATE_SCOPE`

| Value | Meaning |
|---|---|
| `mainnet` (default) | gate only for actions that touch a mainnet balance |
| `semua` | gate for every gated action, testnet included |
| `mati` | the gate is off for **non-mainnet** actions — only in effect when `AA_GATE_OFF_ENABLE=1`; mainnet actions still gate, and every skipped gate is recorded as a `gate_scope` event |

Still locked even with `mati`: `check_value` (amount caps), `allow_mainnet: false` per chain,
`scam_check=bad`, `_check_origin`, and the kill switch.

---

## 10. The agent — wallet, browser, captcha

### 10.1 Wallet mode

| `AA_WALLET_MODE` | Path |
|---|---|
| `wm` (default) | the `wallet-management` wrapper (keys in the Foundry keystore). A kit without the vendor → **fail-closed** with a clear message |
| `internal` / `aa` / `vault` | the aa encrypted vault (`VAULT_PASSWORD`) |
| `off` / `0` / `false` | no wallet at all (non-wallet quests only) |

The connect guard and aa policy still run **on top of** the wrapper — two layers, not a replacement.

### 10.2 Wallet commands

```bash
aa wallet new --identity <id> --chain evm|sol|both --count 1 --mode hd
aa wallet list --identity <id> [--chain evm]
aa wallet balance --identity <id> [--chain base-sepolia]
aa wallet send --chain base-sepolia --identity <id> --to 0x… --amount 0.001 [--broadcast]
aa wallet sol-send --chain solana --identity <id> --to <pubkey> --amount 0.01 [--broadcast]
aa wallet approve --chain base-sepolia --identity <id> --token 0x… --spender 0x… --amount 1 [--unlimited] [--broadcast]
aa wallet import --identity <id> --secret … [--mnemonic]
aa sign message --identity <id> --message "hello" [--origin https://…]
aa sign typed --identity <id> --json '<eip712 json>' | --file f.json
```

Without `--broadcast` it only prepares/simulates.

### 10.3 Browser engines

| `AA_BROWSER_ENGINE` | Notes |
|---|---|
| `chromium` | default; the Chrome wallet extension works, Camoufox doesn't |
| `camoufox` | Firefox-based, gets past managed Turnstile more often; needs the `.venv-cf` venv |

Wallet quests **stay** on Chromium (the Chrome extension doesn't exist on Firefox). Form/captcha quests
may use Camoufox via `engine: camoufox` in the template.

Profile lock: one process per profile (`data/aa-home/profiles/<identity>/<profile>`). A second run
fails at launch — deliberately (the profile is shared, logins must not collide).

### 10.4 Captcha

Captcha solving is **bring-your-own**. The kit ships no key and no solver.

| Provider | Notes |
|---|---|
| `2captcha` | paid, needs `CAPTCHA_API_KEY` |
| `anticaptcha` | paid, needs a key |
| `sctg` | paid, Turnstile/reCAPTCHA only (refuses hCaptcha) |

Any self-hosted solver that speaks the same HTTP shape can be plugged in through
`CAPTCHA_BASE_URL`; that endpoint is your responsibility, not part of this kit.

The order is: in-session attempt first, then your provider. An hCaptcha **image challenge**
still cannot be automated, so the card parks at `needs_operator`.

### 10.5 Identity & profile

```bash
aa identity new <label> [--wallets 1] [--with-email] [--persona …] [--proxy …]
aa identity list | show <id> | clone <src> <baru> | rm <id> | set <id> <field> <value>
aa identity rm  # arsip, bukan hapus kunci
```

Identity ≠ wallet label. `exec_identity` (tracker) picks the aa identity; `AA_WM_LABEL` picks the
wrapper wallet label.

### 10.6 Browser lock

An aa profile uses one lock (`data/aa-home/autopilot.lock`, `fcntl` pattern, released when the process
dies). `_clear_stale_lock()` **deliberately** doesn't remove the SingletonLock while the owning pid is
alive — if a second run fails to launch, check for an old process first; don't delete the lock.

---

## 11. The agent — command catalog

Grouped; run `<command> --help` for the full arguments.

**Core** `init` · `doctor` · `status` · `version` · `mode` · `kill` · `unkill` · `events`

**Gate & permissions** `gate list|scope|approve|reject|poll|expire|get|resend` · `allow add|list|rm`

**Identity** `identity new|clone|list|show|rm|set`

**Wallet & signing** `wallet new|list|balance|send|sol-send|import|approve` ·
`sign message|typed` · `vault export|import|count|password`

**Email** `email add|otp|link|gmail-login|gmail-signup`

**Quest** `quest new|import|list|show|validate|due|remove|probe|run|reap`

**Testnet** `testnet status|faucets|claim|deploy|campaign|estimate`

**Routine** `daily status|plan|run`

**Radar** `radar scan|latest|kinds|clear|sources|add|rm`

**Autopilot** `autopilot plan|status|tick|run|daemon`

**Social** `tg login|verify|me|join|follow` · `x login|status|follow|unfollow|post|like|repost|search|timeline` ·
`dc login|status|servers|progress|channels|follow|grind|read|send|react` ·
`social login|check|warm|status|detect|link` · `session status|save|restore|warm|check`

**Cloudflare** `cf status|assist|clear`

**Other** `ext list|install|remove` · `browser` · `mcp` · `vault`

The commands used most often:

```bash
aa quest list --status due
aa quest probe https://situs.tld/task --identity <id>     # klasifikasi + screenshot
aa quest run <id> --identity <id> --dry                   # rencana, tanpa eksekusi
aa quest run <id> --identity <id>                          # eksekusi
aa quest run <id> --identity <id> --headful                # lihat langsung (butuh Xvfb)
aa quest validate <id>                                     # cek template tanpa jalan
aa testnet claim --chain base-sepolia --identity <id>
aa testnet deploy --chain sepolia --kind erc20 --identity <id>
aa testnet campaign --chain base-sepolia --name demo --rounds 3 --identity <id>
aa autopilot tick                                          # satu putaran
aa autopilot daemon                                        # loop
aa radar scan --identity <id>                              # cari peluang baru
```

---

## 12. The agent — quest lifecycle

### 12.1 Template YAML shape

This kit ships **20 example quest templates** in `agent/config/quests/` (format + flow, no
identities/wallets — everything goes through placeholders). The examples go stale when a site changes:
probe before you run. A new template: `aa quest probe <url>` then `aa quest new <id> <url> --gen`.

Accepted keys (`KNOWN_KEYS`): `id` `name` `url` `chain` `platform` `project` `score`
`tags` `notes` `engine` `budget` `gate` `verify` `steps` `done_markers` `blocked_markers` `daily`
`cooldown_hours` `max_fail` `backoff` `step_timeout` `step_attempts` `allow_llm_retry`
`no_screenshot`. Identity is **not** written in the template — it's chosen at `aa quest run --identity`.

`budget:` (optional) = an ERC20 cap per card: `{approve_max: auto}` → the baseline is learned from the
first run the operator ACCs (auto up to 1.5×, 30-day TTL); `{approve_max: 2}` → a fixed limit of 2
units; `{token: "0x…"}` → the template is only authorized for that token. The chain cap in
`policy.yaml` stays the ceiling and can't be bypassed by a template.

```yaml
id: contoh-quest
name: Contoh Quest
url: https://situs.tld/task
chain: base-sepolia          # kunci policy.yaml; "auto" = resolve chain_map.json saat run
engine: chromium             # opsional: camoufox
platform: generic            # generic | galxe | zealy | layer3 | questn | intract | custom
score: 60
verify: tx                   # auto | none | tx | proof | {selector: "..."} | {js: "..."}
daily: false
cooldown_hours: 24
step_timeout: 30             # detik per langkah
step_attempts: 2
steps:
  - goto: https://situs.tld/task
  - accept_terms: true
  - dismiss_overlays: true
  - fill: {selector: "input[name=wallet]", value: "{wallet}"}
  - click_topmost: "Connect Wallet"
  - wallet: {connect: true, pick: auto}
  - wait: 3
  - click: "Verify"
```

| `verify` | Meaning |
|---|---|
| `auto` | decide from the run's trail |
| `none` | no verification |
| `tx` | a real tx receipt is required |
| `proof` | a custom step must report `verified` |
| `{selector}` / `{js}` | the element/expression must appear; `timeout` optional |

That last check matters: `tx`/`proof` need real evidence, not just a clicked button.
`done_markers`/`blocked_markers` detect terminal pages ("sudah diklaim", "closed").

### 12.2 Step verbs (36)

`goto` `click` `click_optional` `click_topmost` `fill` `form` `wallet` `switch` `follow`
`like` `retweet` `post` `join` `react` `type` `press` `select` `scroll` `wait` `sleep_rand`
`assert_text` `screenshot` `eval` `faucet` `tx` `deploy` `checkin` `manual` `dismiss`
`accept_terms` `dismiss_overlays` `upload` `sign` `api` `if_text` `back`

There is no `navigate`/`wait_for`/`sleep` — use `goto`, `wait`, `sleep_rand`.

### 12.3 Custom step

`data/aa-home/steps/<nama>.py`:

```python
async def run(browser, val, ctx):
    # val = nilai di YAML, ctx = konteks run (identity, wallet, log)
    return {"ok": True, "note": "..."}
```

Bundled example: `email_otp` (fetch the code over IMAP, fill the field, the code is never logged).

### 12.4 Evidence & verdict

Every run writes `exec_runs` + `exec_steps` + a screenshot. `hat-exec.py` scores the evidence
(`proof_qa`, optional vision) before marking `done`; a screenshot that doesn't show the proof
element = `failed`, not `done`.

### 12.5 Lessons

`hat-lesson.py` stores run notes (`lessons.jsonl`) and injects the summary into the next
builder prompt. `HAT_LESSON=0` turns it off (the test suite uses that).

---

## 13. The agent — testnet, faucet, deploy, campaign

```bash
aa testnet status                       # chain terdaftar + saldo
aa testnet faucets --chain base-sepolia
aa testnet claim --chain base-sepolia   # ambil faucet (sering butuh captcha/browser)
aa testnet deploy --chain sepolia --kind erc20
aa testnet campaign --chain base-sepolia --name demo --rounds 3
aa testnet estimate --chain sepolia --name demo
```

The rule: mainnet is locked (`allow_mainnet: false`). Deploy/campaign still hit a gate when
`AA_GATE_SCOPE=mainnet` doesn't apply to a testnet chain — so check `policy.yaml` before
blaming the code.

---

## 14. The agent — radar, autopilot, daily

```bash
aa daily plan                 # rencana rutin hari ini
aa daily run --identity <id>  # jalankan rutin
aa radar scan                 # cari peluang (LLM scoring opsional)
aa radar latest --min-score 70
aa radar sources | add <kind> --trust 0.8 | rm <kind>
aa autopilot plan             # what it will run
aa autopilot tick --headful   # satu putaran
aa autopilot status
```

Tracker mode `auto` uses `aa-autopilot.sh` → `aa autopilot tick`; `aa-sync-runs.py`
turns run results into card updates.

Autopilot is **off by default** (`agent/config/autopilot.yaml: enabled: false`) — the kit must not
farm on its own after install. Turn it on once the install is proven working: change
`enabled: true`, then `aa autopilot plan` to see the plan before `tick`.

---

## 15. Troubleshooting

| Symptom | Real cause | Fix |
|---|---|---|
| `GATE OK` never appears, the script exits with no output | `agent_mode` = `standby`/`off` | set `semi` |
| `hat-exec` exits quietly | `exec_fail_streak ≥ 3` (parked) | reset to `0`; the 2-hour TTL releases it too |
| `wallet wrapper is missing` | kit without the vendor + `AA_WALLET_MODE=wm` | `AA_WALLET_MODE=internal` |
| `suite butuh PIL` | `python3-pil` is missing | `apt install python3-pil` |
| `script path resolves outside the scripts directory` | the cron script is a symlink | replace it with a real copy + `chmod 755` |
| Turnstile keeps failing on Chromium | wrong engine | `AA_BROWSER_ENGINE=camoufox` + `.venv-cf` |
| A wallet quest fails on Camoufox | no wallet extension there | use `chromium` |
| the second browser launch fails | the profile is in use by another process | check ps, don't delete the lock |
| `AA_GATE_SCOPE=mati diabaikan` | `AA_GATE_OFF_ENABLE` isn't `1` | set it explicitly, knowing the risk |
| hCaptcha image challenge | the solver can't handle images yet | park at `needs_operator` |
| `/api/exec/*` answers 401 | stale `at_auth` cookie (epoch bumped) | log in again |
| a card is `done` though it failed | the evidence was scored as passing | check `exec_runs.evidence_json` |
| the UI still shows the old version after an update | `next-server` holds the old build | restart the process after `npm run build` |
| Agent tab empty / Agent data belongs to another host | the `/api/aa/*` routes don't use `HAT_AA_HOME` (bug A1, already patched) — it comes back if a new route hardcodes it | run `bash scripts/audit-aa-home.sh` + `bash scripts/test-aa-home-http.sh`; the official helper is `src/lib/aaHome.ts` |

---

## 16. Security & data

- Values to protect: `.env.local`, `data/aa-home/.env`, the wallet keystore,
  `data/aa-home/data/state.sqlite3`, `data/aa-home/proofs/`.
- All of `data/` is in `.gitignore` — it never enters the repo.
- Gate codes are stored as hashes; the plaintext exists only in the operator's DM.
- `check_value`, `allow_mainnet`, `scam_check`, the domain allowlist, and the kill switch **cannot**
  be switched off by `AA_GATE_SCOPE`.
- Backup: `scripts/hat-backup.sh`; what needs copying = the two databases +
  `proofs/` + the agent `.env`.

---

## 17. Verification checklist (run after install/change)

```
[ ] ./setup.sh --check                  → semua OK
[ ] curl /api/health                    → ok:true
[ ] aa doctor                           → nol gagal wajib
[ ] HAT_GATE_ONLY=1 ./scripts/hat-exec-gated.sh → GATE OK
[ ] HAT_LESSON=0 python3 scripts/test-exec-suite.py -v → 44/44 lolos
[ ] bash scripts/audit-aa-home.sh          → aa-home OK
[ ] bash scripts/test-aa-home-http.sh      → aa-home http OK (butuh `npm run build`)
[ ] agent_mode matches intent (standby means idle)
[ ] aa gate scope                       → mainnet (default)
[ ] aa wallet balance --identity <id>   → RPC hidup
[ ] satu quest --dry                    → rencana masuk akal
[ ] satu quest kecil nyata              → verdict + bukti screenshot
```

---

## 18. Cross-references

- [`README.md`](README.md) — install, verification, configuration, cron, troubleshooting
- `agent/docs/` — agent notes (deploy without a browser, custom steps)
- `src/lib/db.ts` — the real schema; if this document and the schema disagree, **the schema wins**
