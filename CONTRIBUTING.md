# Contributing

Small fixes and well-argued issues are welcome. This kit signs transactions, so behaviour
changes get more scrutiny than wording changes.

## Before you open a PR

1. Run the gates locally: `./setup.sh --check`, `python3 scripts/test-exec-suite.py`
   (44 cases, ~11 minutes), `agent/.venv/bin/python agent/tests/test-p0-gate.py`,
   `agent/.venv/bin/python agent/tests/test-budget.py`, `agent/.venv/bin/python agent/tests/test-p1-20261216.py`,
   `npx tsc -p tsconfig.json --noEmit`, `./scripts/check-language.sh`.
2. Keep comments and operator-facing text in English. The guard fails the build otherwise.
   Strings that match scraped page text, LLM prompts and persisted enum values stay as they
   are — see the allowlist in `scripts/check-language.py`.
3. Do not translate or rewrite SQL, env names, settings keys, card statuses, or the
   `mainnet|semua|mati` gate scopes. They are contracts, not copy.

## What gets merged

- Bug fixes with a reproduction, especially anything touching gates, caps, the vault, or the
  proof path.
- New quest templates that survive `aa quest validate` and a real probe. Mask personal data.
- Documentation fixes that keep commands and paths byte-identical.

## What does not

- Anything that raises a default cap, unlocks mainnet, or removes an approval gate without a
  written threat model.
- Example data that carries a real wallet, email, handle or session.
- Rewrites of the screener keyword sets or page matchers unless you include the sample text
  that motivated the change.

## Reporting a vulnerability

Do not open a public issue with a working exploit — see `SECURITY.md`.
