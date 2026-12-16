# Airdrop Stack — Tracker + Agent

> ⚠️ **Read this first.** The kit drives a browser and **signs transactions** from a wallet you
> supply. Start on **testnet**, use a **separate wallet** (never your main seed), change the
> **PIN** that `setup.sh` generates before the tracker is used, and **do not fund it heavily**.
> Mainnet is locked (`allow_mainnet: false`). Status: **beta** — see `SECURITY.md` and
> `CHANGELOG.md`.

One repo, two components that talk to each other:

- **tracker** (`src/`, `scripts/`, Next.js + SQLite) — screens opportunities out of Telegram
  messages, holds the work-card board, serves the UI and API, validates cards, sends
  notifications.
- **agent `aa`** (`agent/`, Python + Playwright) — the hand that executes: opens the browser,
  runs template steps, handles the wallet, captures proof screenshots.
- **the link** — the tracker calls `agent/.venv/bin/aa` through the `HAT_AA_*` variables that
  `setup.sh` writes into `.env.local`.

```
Telegram ─► hat-poll.sh ─► screen.ts ─► opportunities ─► card (UI)
                                                          │
                                        🧪 Validate ──────┤ verdict ready
                                                          ▼
                            hat-exec-gated.sh ─► hat-exec.py ─► aa quest run
                                                          │
                                        verdict + proof ──┴─► exec_runs / UI
```

---

## What is in the repo

| Path | Contents |
|---|---|
| `setup.sh` | one-command installer (idempotent) plus `--check` |
| `src/` | Next.js app: UI, 41 API routes, `src/lib/*` |
| `scripts/` | poll, LLM screener, research/probe/enrich, template builder, validator, executor and its gate |
| `agent/` | the full `aa` package (code + `install.sh` + default config: `policy.yaml`, `autopilot.yaml`, `providers.yaml`) |
| `config/quests/` | quest templates produced by the builder — **empty** on install (only `.gitkeep`) |
| `public/` | icons + PWA manifest |
| `.github/workflows/ci.yml` | gates on a clean runner: build, aa-home gate, executor suite |

Runtime data is **not** in the repo: `data/`, `.env.local`, `node_modules/`, `.next/`, the
agent venv and `__pycache__` are all gitignored.

---

## Requirements

| Component | Version | Needed for |
|---|---|---|
| Node.js | >= 20 (tested on 24) | tracker (`better-sqlite3` needs a native build) |
| Python | >= 3.11 | agent + some tracker scripts |
| build-essential | — | compiling `better-sqlite3` |
| sqlite3 (CLI) | — | read by the executor gate (`hat-exec-gated.sh`) |
| python3-yaml, python3-requests, python3-pil | — | tracker scripts run on `/usr/bin/python3`, not a venv |

```bash
sudo apt install -y build-essential python3 python3-venv sqlite3 python3-yaml python3-requests python3-pil
```

Other distributions: the same packages through their own package manager (`dnf`, `pacman`,
or `brew install node python sqlite3`).

---

## 1. One-command install

```bash
git clone https://github.com/ealahfak/airdrop-stack-kit.git airdrop
cd airdrop
./setup.sh
```

`setup.sh` runs in order and is safe to repeat:

1. checks prerequisites (`node`, `npm`, `python3`, the `agent/` folder)
2. `npm ci` (falls back to `npm install`) → `npm run build`
3. `agent/install.sh --no-browser` → `agent/.venv` with dependencies (no Chromium download)
4. `aa init --random-vault-password` with `AIRDROP_HOME=data/aa-home`
5. writes `AA_WALLET_MODE=internal` into `data/aa-home/.env` — this kit does not bundle
   `wallet-management`, and the default wallet mode (`wm`) fails closed without that wrapper
6. creates `.env.local` from `.env.example`, then appends the absolute paths `HAT_AA_CWD`,
   `HAT_AA_BIN`, `HAT_AA_CF_BIN`, `HAT_AA_HOME`, `HAT_DB`, `HAT_PROOF_DIR`

Measured on a 6 vCPU VPS: **~3m30s** (npm ci + build + venv + dependencies).

Chromium is not downloaded by the installer (saves ~150 MB). Fetch it when you need it:

```bash
agent/.venv/bin/python -m playwright install chromium
agent/.venv/bin/python -m playwright install-deps chromium   # needs root
```

---

## 2. Verify (run it, don't assume)

```bash
./setup.sh --check
# → ✓ node_modules ✓ .next ✓ agent venv ✓ aa home ✓ .env.local → "SIAP."
```

```bash
npm start -- -p 3112 &
curl -s localhost:3112/api/health
# → {"ok":true,"service":"airdrop-tracker",...}
curl -s -o /dev/null -w '%{http_code}\n' localhost:3112/api/opportunities
# → 401 (no cookie) — auth is alive
```

```bash
agent/.venv/bin/aa doctor
# → {"ok": true, ..., "summary": "N/M OK"}   (checks python/browser/wallet/RPC; N<M is normal on a new home)
```

```bash
sqlite3 data/airdrop.db "INSERT INTO settings(key,value) VALUES('agent_mode','semi')
  ON CONFLICT(key) DO UPDATE SET value='semi';"
HAT_GATE_ONLY=1 ./scripts/hat-exec-gated.sh
# → "GATE OK — mode uji (HAT_GATE_ONLY=1), eksekusi dilewati."
```

`HAT_GATE_ONLY=1` runs the **44-case suite** (`scripts/test-exec-suite.py`) without touching
any card. The first run takes ~11 minutes; later runs skip the suite as long as the gate code
md5 is unchanged (stamp in `data/cron/_gate/suite-stamp`). Force it: `HAT_GATE_FORCE=1`.

---

## 3. Manual install (without `setup.sh`)

```bash
npm ci && npm run build
( cd agent && ./install.sh --no-browser )
AIRDROP_HOME=$PWD/data/aa-home agent/.venv/bin/aa init --random-vault-password
printf 'AA_WALLET_MODE=internal\n' >> data/aa-home/.env
cp .env.example .env.local     # then fill APP_PIN + CRON_TOKEN (§4)
```

Add these to `.env.local` yourself (**absolute** paths):

```
HAT_AA_CWD=<abs>/agent
HAT_AA_BIN=<abs>/agent/.venv/bin/aa
HAT_AA_CF_BIN=<abs>/agent/.venv-cf/bin/python
HAT_AA_HOME=<abs>/data/aa-home
HAT_DB=<abs>/data/airdrop.db
```

---

## 4. Configuration

### 4.1 Tracker — `.env.local`

| Variable | Required | Purpose |
|---|---|---|
| `APP_PIN` | yes | UI login PIN. Cookie `at_auth` = first 32 hex of `sha256("at:<PIN>")`; changing the PIN kills old cookies. `setup.sh` fills 6 random digits |
| `CRON_TOKEN` | yes | Bearer for `/api/cron/*` (poll, event, log, retention). `setup.sh` fills 32 random hex chars |
| `TELEGRAM_BOT_TOKEN` | yes (if you want notifications) | reads channels + sends notifications |
| `TELEGRAM_CHAT_ID` | yes (if you want notifications) | notification target |
| `TELEGRAM_THREAD_ID` | no | topic id when the target is a forum |
| `TELEGRAM_ALLOWED_ID` | no | restrict bot commands to one user id |
| `HAT_AA_BIN` / `HAT_AA_CWD` / `HAT_AA_HOME` | yes | written by `setup.sh`; `aa` is called through these paths, not PATH |
| `HAT_AA_CF_BIN` | no | `.venv-cf` python for the Camoufox engine |
| `HAT_DB` | no | DB path override (default `<repo>/data/airdrop.db`) |
| `HAT_REPO_DIR` | no | repo root when the process runs from another cwd |
| `TG_API_ID` / `TG_API_HASH` | no | Telegram userbot for archiving channel messages |

### 4.2 Agent — `data/aa-home/.env`

Three values matter if gate codes should travel through Telegram:

| Variable | Purpose |
|---|---|
| `TG_REPORT_BOT_TOKEN` | bot that sends gate codes — **must be the same bot** as the tracker's `TELEGRAM_BOT_TOKEN` |
| `TG_OWNER_USER_ID` | where gate codes are DM'd |
| `GATE_VIA_REPORT` | `1` = codes through the tracker bot (default), `0` = through another bot |

The rest is optional and grouped: wallet (`AA_WALLET_MODE`, `VAULT_PASSWORD`), browser
(`AA_BROWSER_ENGINE`, `BROWSER_HEADLESS`, `BROWSER_PROXY`), captcha (`CAPTCHA_PROVIDER`,
`CAPTCHA_API_KEY` — bring your own key, none ships with the kit), social/email (`IMAP_*`, `X_BEARER_TOKEN`, `TG_API_*`), RPC
(`RPC_SEPOLIA`, `RPC_BASE_SEPOLIA`, …). The full list sits in `agent/config/env.example`.

`AA_GATE_SCOPE` = `mainnet` (default: gate only mainnet actions) · `semua` · `mati` (needs
`AA_GATE_OFF_ENABLE=1`). `mati` does **not** skip mainnet — mainnet is always gated, and every
gate that gets skipped is recorded as a `gate_scope` event.

Per-card budget (optional, in the quest template): `budget: {approve_max: auto}` makes the
ERC20 cap follow the template — the baseline is learned from the first run the operator
approves, then auto up to 1.5× that baseline (30-day TTL). The chain cap
`max_tx_token`/`max_daily_token` stays the ceiling. `approve_max: <number>` tightens it
without a baseline. The YAML keys are documented in `agent/config/policy.yaml` and in the
`budget` block comments of `agent/docs/QUESTS.md`.

Behaviour changes from the 16 Dec audit: `approve` without an amount (max uint256) is rejected
unless `AA_ALLOW_UNLIMITED_APPROVAL=1`; `setApprovalForAll` needs `AA_ALLOW_OPERATOR_APPROVAL=1`
**and** a gate; ERC20 approve/transfer is capped by `max_tx_token`/`max_daily_token` in
`policy.yaml` (default 1 / 10 token units). `agent/config/autopilot.yaml` ships **off** — turn
it on yourself once the install is proven to work.

### 4.3 Chains & RPC

`agent/config/policy.yaml` is the source of truth (`allow_mainnet: false` by default).

| Chain | id | Testnet | RPC override |
|---|---|---|---|
| `sepolia` | 11155111 | yes | `RPC_SEPOLIA` |
| `base-sepolia` | 84532 | yes | `RPC_BASE_SEPOLIA` |
| `arbitrum-sepolia` | 421614 | yes | `RPC_ARB_SEPOLIA` |
| `optimism-sepolia` | 11155420 | yes | `RPC_OP_SEPOLIA` |
| `monad-testnet` | 10143 | yes | `RPC_MONAD_TESTNET` |
| `solana-devnet` | — | yes | `RPC_SOL_DEVNET` |
| `base` / `arbitrum` / `solana` | — | no | blocked while `allow_mainnet: false` |

Per-tx and daily limits per mode live in the same file (`balanced` vs `turbo`).

---

## 5. Executor: `agent_mode` + `exec_enabled`

The executor has **two** switches. Both must be on. If either one is off, the cron job exits
`rc=0` with **no output** — it looks like "nothing to do", not like an error.

| Switch | Default | Turn on |
|---|---|---|
| `agent_mode` | `standby` | UI: Settings → Agent Mode → Semi · or `sqlite3 data/airdrop.db "INSERT INTO settings(key,value) VALUES('agent_mode','semi') ON CONFLICT(key) DO UPDATE SET value='semi';"` |
| `exec_enabled` | `0` | UI: **Agent** tab → "⚙️ Executor" panel → **Enable executor** (writes `exec_enabled=1`) · or SQL (below) |

Through the UI, picking **Semi** already writes `exec_enabled=1`; `auto`/`standby`/`off` write
`0`. Only the manual SQL path needs care: set both.

Other settings you will likely touch (table `settings`, written through
`POST /api/settings/llm` or straight into the DB):

| Key | Default | Purpose |
|---|---|---|
| `exec_identity` | `executor1` | `aa` identity label used to execute |
| `exec_daily_max` | `5` | cards per day |
| `wm_label` | `executor1` | wallet label (when `AA_WALLET_MODE=wm`) |

`scripts/hat-exec-gated.sh` **stays locked** while `agent_mode != semi` (it prints
`🔒 Mode Standby — executor semi terkunci` then `exit 0`). With `agent_mode=semi` but
`exec_enabled=0` it prints nothing at all. That silence is the second failure mode.

```bash
# UI: Settings → Agent Mode → Semi, then Agent tab → Enable executor
# or straight into the DB:
sqlite3 data/airdrop.db "INSERT INTO settings(key,value) VALUES('agent_mode','semi')
  ON CONFLICT(key) DO UPDATE SET value='semi';"
sqlite3 data/airdrop.db "INSERT INTO settings(key,value) VALUES('exec_enabled','1')
  ON CONFLICT(key) DO UPDATE SET value='1';"
```

What the gate runs on every tick:

1. mode must be `semi` (`auto` belongs to the autopilot driver, mutual exclusion)
2. drift check on `hat-exec.py`, `hat_common.py`, `aa-sync-runs.py` (repo vs the copy)
3. `scripts/audit-aa-home.sh` keeps the code from hardcoding `$HOME/.airdrop-agent` again
4. the `test-exec-suite.py` suite (only when the gate code md5 changed)
5. then `hat-exec.py`: one `status='acc'` card per tick, verdict + proof written back

Gate 6: the template folder in the agent home is still empty → the executor stops with
`🚨 nol template kebaca`. This package ships **20 examples** in `agent/config/quests/`; import
one, then validate it (examples go stale — probe first):

```bash
agent/.venv/bin/aa quest import agent/config/quests/dow-points.yaml
agent/.venv/bin/aa quest probe https://app.dowprotocol.com/points --identity <id>
agent/.venv/bin/aa quest validate dow-points
```

A new template from a live page: `aa quest new <id> <url> --gen`.

Card flow: `new` → worked on → **🧪 Validate** (`hat-validate.py`: chain, prestate, wallet,
mainnet gate) → `valid` → **🚀 queued** (`acc`) → executed → `done` or parked
(`needs_operator`, e.g. captcha/OTP).

---

## 6. Running it

```bash
npm start -- -p 3112            # tracker on :3112 (bare `npm start` uses :3000)
agent/.venv/bin/aa doctor       # check the agent any time
```

Example schedule (replace `<abs>` with the repo path; the scripts use relative paths, so
`cd <abs>` is required):

```
*/5   * * * *  cd <abs> && ./scripts/hat-poll.sh
*/15  * * * *  cd <abs> && ./scripts/hat-exec-gated.sh
*/30  * * * *  cd <abs> && python3 scripts/hat-research.py
*/30  * * * *  cd <abs> && python3 scripts/hat-enrich.py
5     1 * * *  cd <abs> && python3 scripts/hat-digest.py
0     3 * * *  cd <abs> && ./scripts/hat-backup.sh
```

Notifications are only sent when both `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` are set.
Without them every job still runs; the output just stops at cron's stdout.

systemd: the agent unit template is at `agent/templates/systemd/airdrop-agent.service`. No
tracker timer ships with the kit — use the cron lines above.

---

## 7. Data & backups

| Path | Contents |
|---|---|
| `data/airdrop.db` | opportunities, cards, projects, tasks, settings, exec_runs |
| `data/aa-home/data/state.sqlite3` | agent state: identities, wallets, quest cache, gates |
| `data/aa-home/proofs/` | execution proof screenshots |
| `data/cron/_gate/` | suite logs + gate stamps |
| `data/backups/` | output of `scripts/hat-backup.sh` |

Back up all of it on a schedule; every path above is gitignored and never reaches the repo.
`VAULT_PASSWORD` in `data/aa-home/.env` must be stored separately — without it the wallets and
sessions in the agent vault cannot be opened.

---

## 8. Updating

```bash
git pull
npm ci && npm run build
( cd agent && ./install.sh --no-browser )   # skip when the agent did not change
./setup.sh --check
```

After `npm run build`, **restart** the Next.js process — the old one keeps the old build.

---

## 9. Security

- Secrets live in `.env.local`, `data/aa-home/.env`, the agent vault and the wallet keystore —
  all outside git. Never commit them.
- `APP_PIN` + `CRON_TOKEN` are generated randomly by `setup.sh`; `./setup.sh --check` **fails**
  if they are still example/empty values or if `.env.local` / `data/airdrop.db` /
  `data/aa-home/.env` are not `600` (`data/` = `700`).
- **Change the PIN manually** after `setup.sh` (`APP_PIN` in `.env.local`). While the PIN is
  still the one setup generated, `--check` keeps warning (compared through the
  `APP_PIN_AUTO_SHA` hash; the PIN itself is never printed).
- The Telegram userbot session is stored encrypted in `data/tg-session.enc` (AES-256-GCM, key =
  `sha256(CRON_TOKEN)`, mode 600) — not as plaintext in the `settings` table.
- The UI and API belong on localhost or behind a TLS reverse proxy. `/api/cron/*` and
  `/api/exec/*` use Bearer/cookie auth; `/api/health` is public on purpose.
- The mainnet gate (`AA_GATE_SCOPE=mainnet`) sends a 6-character code to the operator's DM;
  without `approve <id> <CODE>` no mainnet action runs. `allow_mainnet: false` in `policy.yaml`
  still wins over everything.

---

## 10. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `🔒 Mode Standby` every tick | `agent_mode` is not `semi` | set `semi` (§5) |
| `🚨 GATE hat-exec GAGAL` | the 44-case suite failed | read `data/cron/_gate/exec-suite-<date>.log` |
| Agent tab empty / wrong identity | `HAT_AA_HOME` empty → falls back to `$HOME/.airdrop-agent` | run `./setup.sh`, then restart the server |
| `... gagal verifikasi` when validating a card | `HAT_AA_BIN` empty / `aa` not on PATH | fill `.env.local` (`setup.sh` does this) |
| Wallet refuses every action | `AA_WALLET_MODE=wm` but the wrapper is missing | `AA_WALLET_MODE=internal` (the kit default) |
| Quest stops at a captcha | no solver configured | set `CAPTCHA_PROVIDER` + key, or finish it by hand (the card parks) |
| `aa` cannot find a browser | Chromium not downloaded | `agent/.venv/bin/python -m playwright install chromium` |
| Card stays "waiting" although cron succeeded | wrong `HAT_DB`/cwd | run the script from the repo root (`cd <abs>`) |

---

## 11. Script catalog (`scripts/`)

| Script | Purpose |
|---|---|
| `hat-poll.sh` | pull messages → `/api/cron/poll` → screener |
| `hat-screen-llm.py` | rescues cards the heuristic rejected (optional, needs an LLM) |
| `hat-research.py` / `hat-probe.py` / `hat-enrich.py` | card research, page classification, enrichment |
| `hat-build-template.py` | build a YAML template from a page (LLM builder, optional) |
| `hat-validate.py` | card validation gate (chain, prestate, wallet, mainnet) |
| `hat-exec-gated.sh` → `hat-exec.py` | executor: one card per tick + guard suite |
| `hat-eval.py` / `hat-missions.py` | evaluate LLM output, detect daily missions |
| `hat-digest.py` | daily digest to Telegram |
| `hat-backup.sh` / `hat-retensi.sh` / `prune-proofs.py` | DB backup, message retention, proof archiving |
| `aa-autopilot.sh` / `aa-sync-runs.py` | `auto` mode driver (the agent runs itself) |
| `audit-aa-home.sh` / `test-aa-home-http.sh` / `test-exec-suite.py` | gates (used by CI) |

---

## License

MIT — see [LICENSE](LICENSE). The `agent/` package ships its own MIT license.

Docs: [`PANDUAN.md`](PANDUAN.md) — full reference (data flow, every mode, env vars, card
status, gates, wallet/browser/captcha, quest cycle, troubleshooting).
Agent package: [`agent/docs/`](agent/docs) and [`agent/README.md`](agent/README.md).

> Language note: the documentation is English. CLI output, log lines and UI copy are still
> Indonesian until the code-string pass lands, so quoted command output above keeps its
> original wording.
