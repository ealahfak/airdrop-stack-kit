# SECURITY — Airdrop Stack Kit

This kit **drives a browser and signs transactions** from a wallet you create or import
yourself. Treat it as an operator tool, not a consumer app.

## Non-negotiables

1. **Start on testnet.** Mainnet is locked (`allow_mainnet: false`). Opening it is a deliberate
   operator decision, never a default.
2. **Use a separate wallet.** Never your main seed or account. Create a wallet for this kit.
3. **Change the tracker PIN.** `setup.sh` generates a random PIN, and that PIN **must be
   changed manually** (`APP_PIN` in `.env.local`) before the tracker is used or exposed
   outside the host. While the PIN is still the generated one, `./setup.sh --check` warns.
4. **Do not expose the port raw.** The UI and API belong on localhost or behind a TLS reverse
   proxy. `/api/cron/*` and `/api/exec/*` use Bearer/cookie auth; `/api/health` is public on
   purpose.
5. **Protect the secret files.** `.env.local`, `data/aa-home/.env`, `data/*.db` and
   `data/tg-session.enc` must be `600`; `data/` must be `700`. The kit never needs `.env`,
   `.key` or `.pem` files in git.
6. **Respect the caps.** `max_tx_native`, `max_tx_token`, `max_daily_*` and the kill switch are
   the emergency brake. Do not raise them without a reason, and do not fund this wallet
   heavily.

## Reporting a vulnerability

- Do **not** open a public issue containing an exploit or a PoC that can be used as-is.
- Use **GitHub Security Advisories** (repo *Security* tab → *Report a vulnerability*), or
  contact the repo owner privately.
- Include: version/commit, reproduction steps, impact, and whether local access is required.
- You get an acknowledgement, then a note when the fix ships.

## Scope

Covers the code in this repo (Next.js tracker + the `aa` agent). **Out of scope:** third-party
sites that templates run against (a bug there is not a bug here), your host configuration, and
any attempt against other people's accounts.

## Liability

The software ships as-is (see `LICENSE`), with no warranty. You choose the target, the wallet
and the amount. Losing funds to a hostile target, a mistyped label or a leaked PIN is the
operator's risk — the kit only supplies the fences (`scam_check`, approval gates, caps, kill
switch).

## Status

`v0.1.0-beta` — for experienced operators. Known P1/P2 gaps: gate attempt limits, SSRF surface
on template URLs, and the `aa doctor` categories. They are tracked in the commit history.
