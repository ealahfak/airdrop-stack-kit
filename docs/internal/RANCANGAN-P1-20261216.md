# DESIGN — Follow-up to the 16 Dec re-audit (P1 funds/secrets + public readiness)

Status: **design, not executed — waiting on ACC.**
Object: `ealahfak/airdrop-stack-kit` @ `51b3a50`. Source: external audit "Laporan audit ulang"
16 Dec (separate sandbox). This document **re-verifies** every claim against the code in the same
repo; a claim that's wrong gets corrected, not followed.

---

## 1. Claim verdicts (verified 16 Dec in `/root/.hermes/cache/scratch/stack-clone`)

| # | Audit claim | Verdict | Evidence |
|---|---|---|---|
| 1 | Repo is already Public; its gate is an announcement, not access | **TRUE** | `gh api repos/.../airdrop-stack-kit` → `private=false` |
| 2 | `./setup.sh` + `--check` + the `--check` negative pass | **TRUE** | verified earlier (rc=0, SIAP, 3 × ✗ when forced to the example values) |
| 3 | Server: `/api/health` 200, no login 401, correct cookie 200, wrong one 401 | **TRUE** | re-tested in a clean copy on :3199 → `200/401/200/401` |
| 4 | `test-p0-gate` 9/9, `test-budget` 8/8, 20 templates, `audit-aa-home` OK, `tsc` 0 | **TRUE** | re-run in this repo |
| 5 | `SECURITY.md` doesn't exist | **TRUE** | `ls` → not there |
| 6 | No release tag / CHANGELOG | **TRUE** | `git tag` empty, no `CHANGELOG.md` |
| 7 | `.gitignore` doesn't cover `.env` / `*.key` / `*.pem` | **TRUE** | `.gitignore` only has `.env.local` |
| 8 | `foreign_keys` off | **TRUE** | `src/lib/db.ts:9-10` only `journal_mode`+`busy_timeout`; `aa/db.py` has no pragma |
| 9 | `latest_proof` global fallback | **TRUE** | `scripts/hat-exec.py:607-625` (`best_any` used when there's no identity prefix) |
| 10 | `proof_qa` fail-open + sends the screenshot to an external LLM | **TRUE** | `hat-exec.py:867-877` (`return None` when vision is absent), `provider_chain` sends images |
| 11 | SSRF in `check_page` | **TRUE** | `scripts/hat-validate.py:260` + `hat-exec.py:519` — no scheme/host validation; the URL comes from the card (channel link) |
| 12 | Token in argv of `hat-poll.sh` | **TRUE** | `scripts/hat-poll.sh:5` → `curl -H "Authorization: Bearer $TOKEN"` (shell expansion ⇒ visible in `ps`) |
| 13 | "Gate TTL/attempt limit" | **PARTIAL** | the TTL **exists** (`gates._ttl`, default 720 min); an attempt limit on the code **does not** (`gates._check_code` has no counter) |
| 14 | Traversal in `vault._path` | **PARTIAL** | `vault.py:80-81` doesn't sanitise, but `put_secret/get_secret` go through `config.slug()`; the live unsafe path is `load_evm(key)` (`vault.py:178`) with a label from the DB/CLI — needs a label writer, not remote |
| 15 | Internal docs shipped publicly (live instance paths) | **PARTIAL** | only **1** file carries `/root/projects/...` (`RANCANGAN-budget-fleksibel:7`); the two `RANCANGAN-*.md` files do hold internal audit history |
| 16 | CI doesn't test `setup.sh`/`agent/config`/`agent/tests`, P0/budget never run, no lint | **TRUE** | `.github/workflows/ci.yml:10-16`, the job is audit + `test-exec-suite` only |
| 17 | `aa doctor` flags identity/wallet/Telegram/browser/forge "rusak" on a fresh install | **TRUE** | `aa/cli.py:92-134` registered without `optional=True`; the `pending` mechanism exists (`cli.py:151-161`) but only `captcha` uses it |
| 18 | `setup.sh` says :3000, README verifies on :3112 | **TRUE** | `setup.sh:135`, `README.md:98-101`, `PANDUAN.md:19/72` |
| 19 | `npm ci` fails with `node-gyp fchown EPERM` = sandbox limitation | **NOT REFUTED** | the same path on this host `rc=0`; not a repo defect |
| 20 | `aa doctor` 15/25 in the sandbox | **NOT A DEFECT** | 27/27 on this host; the number depends on RPC/network |

## 2. Corrections to the report

- The claim "two files carry live instance paths" → **only one** does; what's true for both files
  is "they carry internal audit history".
- The claim "gate TTL" → the TTL exists; all that's missing is an attempt limit on the code.
- Vault traversal: the impact is **not** remote — it needs a label the operator/DB controls.
  Still worth fixing (cheap), but it isn't a public escalation path.

## 3. Fix plan

### A. Funds & secrets (done first)

| Item | Change | Test |
|---|---|---|
| A1 `.gitignore` | add `.env`, `.env.*` (except `!.env.example`), `*.key`, `*.pem`, `*.p12`, `id_rsa*` | `git check-ignore -v .env test.key` = ignored |
| A2 `hat-poll.sh` token in argv | send the header via stdin: `printf 'header = "Authorization: Bearer %s"\n' "$TOKEN" \| curl -K - …` | `ps` while it runs holds no token; the endpoint still returns 200 |
| A3 `vault._path` | refuse a `name` containing `/`, `\`, `..`, or an empty string → `Denied`; labels may still use letters/digits/`-_.` | test: `load_evm("../../x")` → Denied; a normal label still works |
| A4 `foreign_keys` | `src/lib/db.ts` + `aa/db.py`: `PRAGMA foreign_keys=ON` on connect | `PRAGMA foreign_keys` = 1; suite 44/44 + live-style pytest with no regression |
| A5 `latest_proof` | when `identity` is given and no PNG carries that identity prefix → **None** (no fallback), the reason goes into the feedback | test: a PNG belonging to another identity is not used as proof |
| A6 `proof_qa` (privacy + fail-open) | (a) a `None` reason always goes back to the card (never silent), (b) a consent gate `HAT_VISION_EXTERNAL=1` for sending images to the provider; default **0** = no send, verdict "vision eksternal off" | test: empty env → no network call, the reason is visible |
| A7 `check_page` / `_http_ok` | `http/https` only, refuse loopback/private/link-local hosts & `file:`/`gopher:`; redirects re-checked | test: `http://127.0.0.1`, `http://169.254.169.254`, `file:///etc/passwd` → refused before the request |

### B. Public release readiness
- `SECURITY.md`: how to report, the ban on mainnet/large funds, limits of liability.
- Move `RANCANGAN-*.md` → `docs/internal/` + a note "dokumen historis internal".
- Risk warning at the **top** of the README (not just §9).
- `CHANGELOG.md` + tag `v0.1.0-beta` (once A+B land).

### C. CI
- Fast job (runs on every PR): `tsc --noEmit`, `agent/tests/test-p0-gate.py`,
  `agent/tests/test-budget.py`, the `setup.sh --check` negative.
- `paths:` add `setup.sh`, `agent/config/**`, `agent/tests/**`, `SECURITY.md`.

### D. Cosmetic
- `doctor`: mark identity/wallets/telegram_*/browser/forge/x/discord/email/solana as
  `optional=True` (category "belum aktif"), leave these as fail-hard: `home_0700`, `env_0600`,
  `vault_password`, `kill`, `policy`, `rpc_*`.
- Align the port in `setup.sh`/`PANDUAN` with the README (3000 default, 3112 as an explicit example).

## 4. Test gates

`test-p0-gate` 9/9 · `test-budget` 8/8 · `test-exec-suite` 44/44 · `setup.sh` rc=0 ·
`--check` SIAP + its negative stays red · `tsc` 0 · `bash -n` on the touched scripts ·
`aa doctor` on a fresh install = "belum aktif", not "rusak" · secret scan of tracked files + history = 0.

## 5. Risks

- A4 (foreign_keys ON) can surface latent FK violations in an old DB → run
  `PRAGMA foreign_key_check` first; if there are orphan rows, clean them **before** enabling it.
- A5 changes the proof path: cards that have been "riding" on another identity's screenshot will
  now fail → intended, but it can raise parking until templates name screenshots per identity.
- A6 default off lowers automatic QA quality until the operator turns consent on.
- A7 can block cards that use a local (dev) URL — document the `HAT_ALLOW_PRIVATE_URL=1` override
  for self-testing.

## 6. Deliberately out of scope

The remaining P2, `npm audit` + Dependabot (needs a registry/CI), CI badge, CONTRIBUTING/issue
template, and an `aa doctor` category split deeper than the `optional` marking.

---

## 7. EXECUTION RESULTS (16 Dec 2026) — A + B + C

| Item | Realisation | Evidence |
|---|---|---|
| A1 | `.gitignore`: `.env`, `.env.*` (+`!.env.example`), `*.key`, `*.pem`, `*.p12`, `id_rsa*` | `git check-ignore` passes for 4 names (P1 test) |
| A2 | `hat-poll.sh` sends the token via stdin `curl -K -` | `ps` holds no token (argv is the URL only) |
| A3 | `vault._path` refuses `/`, `\`, `..`, empty; `kind` checked too | P1 test: 5 names refused, a normal label passes |
| A4 | `foreign_keys=ON` in `src/lib/db.ts`; pragma in `aa/db.py` (no-op) | `pragma foreign_keys=1`, `foreign_key_check=[]` |
| A5 | `latest_proof(identity)` with no global fallback | P1 test: another identity's PNG → `None` |
| A6 | `proof_qa` opt-in via `HAT_VISION_EXTERNAL=1`; the reason logged under `proof.proof_qa` | P1 test: without the env → `(None, "vision eksternal off…")` |
| A7 | `hat_common.url_public()`; used by `check_page` + `_http_ok` | P1 test: 127.0.0.1 / 169.254.169.254 / file:// / localhost refused; a public IP passes |
| B | `SECURITY.md`, `CHANGELOG.md`, `docs/internal/` (3 RANCANGAN + README), risk warning above the README, PIN must be changed | files present; `--check` warns as long as the PIN is still the setup PIN (hash `APP_PIN_AUTO_SHA`) |
| C | CI job `fast`: tsc + test-p0 + test-budget + test-p1 + `bash -n` + the default-secret gate (must go RED); `paths:` widened | workflow YAML valid, steps run locally one at a time |

Fixture change that was needed: `test-exec-suite.py` names its PNG `stub.png` (no identity
prefix) — the old behaviour A5 now refuses. The fixture was changed to mimic the engine
(`<identity>_stub.png`) and the check uses the suffix; the suite is back to 44/44.

Tests: `test-p0-gate` 9/9 · `test-budget` 8/8 · `test-p1` 5/5 (venv python 3.12 + requirements,
mimicking CI) · `test-exec-suite` 44/44 · `tsc` 0 · the `--check` negative stays red.
