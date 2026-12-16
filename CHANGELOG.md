# Changelog

Format: [Keep a Changelog](https://keepachangelog.com/id/1.1.0/). Versi mengikuti semver.

## v0.1.0-beta — 2026-12-16

Rilis publik pertama; label **beta** karena sisa backlog P1/P2 masih terbuka
(`docs/internal/`).

### Keamanan — gate & dana (agent `aa`)
- `approve` tanpa amount (max uint256) **ditolak**; bypass eksplisit
  `AA_ALLOW_UNLIMITED_APPROVAL=1` dan tercatat sebagai event `approval`.
- `setApprovalForAll(true)` wajib `AA_ALLOW_OPERATOR_APPROVAL=1` **dan** gate ACC.
- Cap ERC20 baru: `max_tx_token` / `max_daily_token` (default 1 / 10 unit) dihitung dari
  `decimals()` on-chain; plafon ini tidak bisa dilewati template.
- `eth_sendTransaction` dari halaman kini lewat `scam_check` + connect gate + allowlist
  kontrak yang nyata (dulu hardcode `contract_ok=True` tanpa cek origin).
- `AA_GATE_SCOPE=mati` **tidak** lagi melewati aksi mainnet; setiap gate yang dilewati
  dicatat sebagai event `gate_scope` + notice sekali sehari.
- Payload gate memakai calldata **utuh** + `data_len`/`data_sha256` (dulu dipotong 4000
  karakter sehingga dua transaksi berbeda bisa berbagi satu persetujuan).
- Budget per template (`budget: {approve_max: auto}`): baseline belajar dari run yang
  di-ACC operator (auto ≤1.5×, TTL 30 hari), plafon chain tetap menang.

### Keamanan — instalasi
- `setup.sh` membuat `APP_PIN` 6 digit dan `CRON_TOKEN` 32 hex **acak**; `--check`
  menolak nilai contoh/kosong dan permission longgar (`.env.local`, DB, `.env` agent).
- PIN buatan setup diberi penanda hash (`APP_PIN_AUTO_SHA`); `--check` memperingatkan
  sampai PIN diganti manual.
- Sesi userbot Telegram disimpan terenkripsi (`data/tg-session.enc`, AES-256-GCM, 0600)
  dengan migrasi otomatis dari tabel `settings`.
- `.gitignore` menutup `.env*`, `*.key`, `*.pem`, `*.p12`, `id_rsa*`, sesi userbot.
- `vault._path` menolak nama berisi `/`, `\`, `..` (path traversal).
- `hat-poll.sh` mengirim token lewat stdin (`curl -K -`), bukan argv.
- `check_page`/`_http_ok` menolak skema non-HTTP dan host internal/privat (SSRF);
  override uji lokal: `HAT_ALLOW_PRIVATE_URL=1`.
- `latest_proof` tidak lagi memakai screenshot identity lain sebagai bukti.
- `proof_qa` mengirim gambar ke provider LLM eksternal hanya bila `HAT_VISION_EXTERNAL=1`;
  alasannya selalu dicatat di `proof.exec`.
- `foreign_keys=ON` di tracker (skema punya `REFERENCES`); no-op di DB agent.

### Perbaikan operator
- `AA_WALLET_MODE` mengikuti `data/aa-home/.env` (default `internal`) — tidak lagi dipaksa
  `wm` pada instalasi yang tidak membundel wallet-management.
- `QUEST_DIR` validasi mengikuti `HAT_AA_HOME`; `bot.ts` memakai `HAT_AA_*`,
  `triggerHatExec` memakai path absolut, pesan jujur bila agent belum dikonfigurasi.
- Autopilot default **mati**; template systemd/launchd memakai `__AA_HOME__`.

### Uji
- `agent/tests/test-p0-gate.py` (9 kasus negatif), `agent/tests/test-budget.py` (8),
  `scripts/test-exec-suite.py` 44/44, `tsc --noEmit` 0 error, `setup.sh --check` bersih.
