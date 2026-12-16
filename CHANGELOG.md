# Changelog

Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions follow semver.

## v0.1.0-beta — 2026-12-16

First public release. It carries the **beta** label because P1/P2 backlog items are still open
(`docs/internal/`).

### Security — gates & funds (`aa` agent)
- `approve` without an amount (max uint256) is **rejected**; the explicit bypass
  `AA_ALLOW_UNLIMITED_APPROVAL=1` is allowed and recorded as an `approval` event.
- `setApprovalForAll(true)` requires `AA_ALLOW_OPERATOR_APPROVAL=1` **and** an approval gate.
- New ERC20 caps: `max_tx_token` / `max_daily_token` (default 1 / 10 units), derived from
  on-chain `decimals()`; a template cannot lift the chain ceiling.
- `eth_sendTransaction` from a page now goes through `scam_check`, the connect gate, and the
  real contract allowlist (it used to hardcode `contract_ok=True` with no origin check).
- `AA_GATE_SCOPE=mati` no longer skips mainnet actions; every skipped gate is written as a
  `gate_scope` event plus a once-a-day notice.
- Gate payloads carry the **whole** calldata plus `data_len`/`data_sha256` (it used to be
  truncated at 4000 characters, so two different transactions could share one approval).
- Per-template budget (`budget: {approve_max: auto}`): the baseline is learned from a run the
  operator approved (auto up to 1.5×, 30-day TTL), and the chain cap still wins.

### Security — installation
- `setup.sh` generates a random 6-digit `APP_PIN` and a 32-hex `CRON_TOKEN`; `--check` rejects
  example/empty values and loose permissions (`.env.local`, the DB, the agent `.env`).
- The generated PIN leaves a hash marker (`APP_PIN_AUTO_SHA`); `--check` keeps warning until
  the PIN is changed by hand.
- The Telegram userbot session is stored encrypted (`data/tg-session.enc`, AES-256-GCM, 0600)
  with an automatic migration from the `settings` table.
- `.gitignore` covers `.env*`, `*.key`, `*.pem`, `*.p12`, `id_rsa*` and the userbot session.
- `vault._path` rejects names containing `/`, `\` or `..` (path traversal).
- `hat-poll.sh` sends the token through stdin (`curl -K -`), not through argv.
- `check_page` / `_http_ok` reject non-HTTP schemes and internal/private hosts (SSRF); local
  testing override: `HAT_ALLOW_PRIVATE_URL=1`.
- `latest_proof` no longer accepts another identity's screenshot as proof.
- `proof_qa` sends an image to an external LLM provider only when `HAT_VISION_EXTERNAL=1`; the
  reason is always recorded in `proof.proof_qa`.
- `foreign_keys=ON` in the tracker (its schema declares `REFERENCES`); a no-op in the agent DB.

### Operator fixes
- `AA_WALLET_MODE` follows `data/aa-home/.env` (default `internal`) instead of being forced to
  `wm` on an install that does not bundle wallet-management.
- Quest validation `QUEST_DIR` follows `HAT_AA_HOME`; `bot.ts` uses `HAT_AA_*`, `triggerHatExec`
  uses an absolute path, and an unconfigured agent now answers honestly.
- Autopilot ships **off**; the systemd/launchd templates use `__AA_HOME__`.

### Tests
- `agent/tests/test-p0-gate.py` (9 negative cases), `agent/tests/test-budget.py` (8),
  `agent/tests/test-p1-20261216.py` (5), `scripts/test-exec-suite.py` 44/44,
  `tsc --noEmit` 0 errors, `setup.sh --check` clean.
