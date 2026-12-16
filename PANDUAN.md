# PANDUAN LENGKAP — Airdrop Tracker + Airdrop Agent

Satu repo, dua komponen yang saling bicara: **tracker** (Next.js, otak + meja kerja) dan
**agent `aa`** (Python + Playwright, tangan yang mengeksekusi). Dokumen ini menjelaskan
keduanya sampai ke tingkat perintah: fungsi, cara pakai, semua mode, semua env, alur status,
titik gagal yang nyata.

Instalasi + verifikasi ada di [`README.md`](README.md). Dokumen ini yang menjelaskan **kenapa**
dan **apa arti setiap tombol**.

---

## 0. Peta komponen

```
Telegram (channel / grup)
        │  pesan + link
        ▼
┌──────────────────────────── tracker (Next.js, :3000) ────────────────────────────┐
│  hat-poll.sh ─► /api/cron/poll ─► screen.ts (heuristik, tanpa LLM)               │
│                                        │ lolos                                │
│                                        ▼                                      │
│                                  opportunities (status=new)                     │
│  hat-research / hat-probe / hat-enrich ─► riset, probe form, enrich             │
│                                        │                                      │
│  kartu digarap (UI) ─► project + workspace + template YAML (lewat builder LLM)   │
│                                        │                                      │
│  🧪 Validasi (hat-validate.py) ─► verdict ready | needs_operator | blocked      │
│                                        │ ready                                │
│  🚀 masuk antrean (status=acc) ─► hat-exec-gated.sh ─► hat-exec.py              │
└────────────────────────────────────────┼────────────────────────────────────────┘
                                         │  $HAT_AA_BIN quest run <id> --identity <label>
                                         ▼
┌──────────────────────────── agent aa (Python + browser) ─────────────────────────┐
│  aa/cli.py ─► quest/runner.py ─► browser/engine.py (Chromium | Camoufox)         │
│                                ├─► browser/guards.py  (connect/chain/origin gate)│
│                                ├─► wm_bridge.py        (wallet: WM | vault aa)   │
│                                ├─► browser/captcha.py  (Turnstile/hCaptcha)      │
│                                └─► steps/*.py          (custom step)             │
│  hasil: verdict + screenshot bukti ─► tracker: exec_runs / exec_steps            │
└──────────────────────────────────────────────────────────────────────────────────┘
```

Dua database, dua pemilik:

| Database | Pemilik | Isi |
|---|---|---|
| `data/airdrop.db` | tracker | peluang, kartu, settings, exec_runs, task, pesan |
| `data/aa-home/data/state.sqlite3` | agent | identity, wallet, quest cache, run agent |

Titik sambung = env `HAT_AA_*` di `.env.local` (lihat §2.1).

---

## 1. Pasang & buktikan

```bash
git clone https://github.com/ealahfak/airdrop-stack-kit.git airdrop
cd airdrop
./setup.sh              # npm ci → npm run build → agent/install.sh → aa init → .env.local
./setup.sh --check      # verifikasi saja, tidak mengubah apa pun
```

`setup.sh` juga menulis `AA_WALLET_MODE=internal` ke `data/aa-home/.env` bila
`vendor/wallet-management` tidak ada — tanpa itu jalur wallet default (`wm`) menolak jalan
(fail-closed, bukan fallback diam-diam).

Bukti minimum sebelum dipakai:

```bash
npm start &                                   # tracker
curl -s localhost:3000/api/health             # → {"ok":true,...}
agent/.venv/bin/aa doctor                    # komponen agent
HAT_GATE_ONLY=1 ./scripts/hat-exec-gated.sh   # → "GATE OK — mode uji ..."
```

Tiga baris terakhir itu penting: `aa doctor` memeriksa Python/browser/wallet/RPC, dan
`HAT_GATE_ONLY=1` menjalankan **suite 44 kasus** tanpa mengeksekusi kartu.

---

## 2. Konfigurasi

### 2.1 Tracker — `.env.local`

| Variabel | Wajib | Fungsi |
|---|---|---|
| `APP_PIN` | ya | PIN login UI. Cookie `at_auth` = `sha256("at:<pin>:<epoch>")`. Ganti PIN = semua cookie lama mati. `setup.sh` mengisi 6 digit acak |
| `CRON_TOKEN` | ya | Bearer untuk `/api/cron/*` (poll, event, log, retensi). `setup.sh` mengisi 32 hex acak |
| `TELEGRAM_BOT_TOKEN` | ya | bot pembaca channel + pengirim notifikasi |
| `TELEGRAM_CHAT_ID` | ya | tujuan notifikasi (grup/channel) |
| `TELEGRAM_THREAD_ID` | tidak | topic id kalau tujuan = forum |
| `TELEGRAM_ALLOWED_ID` | tidak | batasi perintah bot ke satu user id |
| `HAT_AA_BIN` | ya | `<abs>/agent/.venv/bin/aa` |
| `HAT_AA_CWD` | ya | `<abs>/agent` (cwd saat aa dipanggil) |
| `HAT_AA_HOME` | ya | `<abs>/data/aa-home` (= `AIRDROP_HOME` agent) |
| `HAT_AA_CF_BIN` | tidak | python `.venv-cf` untuk engine Camoufox |
| `HAT_DB` | tidak | override path DB (default `data/airdrop.db`) |
| `TG_API_ID` / `TG_API_HASH` | tidak | userbot Telegram (arsip pesan lama) |

### 2.2 Agent — `data/aa-home/.env`

Dikelompokkan; semua opsional kecuali tiga pertama.

**Gate & laporan**

| Variabel | Default | Fungsi |
|---|---|---|
| `TG_REPORT_BOT_TOKEN` | — | bot pengirim kode gate. **Harus sama** dengan `TELEGRAM_BOT_TOKEN` tracker |
| `TG_OWNER_USER_ID` | — | tujuan DM kode gate |
| `GATE_VIA_REPORT` | `1` | `1` = kode lewat bot tracker, `0` = lewat bot laporan alternatif |
| `AA_GATE_SCOPE` | `mainnet` | `mainnet` \| `semua` \| `mati` — lihat §9.3 |
| `AA_GATE_OFF_ENABLE` | — | `1` = izinkan `mati` benar-benar mematikan gate |

**Wallet**

| Variabel | Default | Fungsi |
|---|---|---|
| `AA_WALLET_MODE` | `wm` | `wm` (keystore Foundry via wrapper) \| `internal`/`aa`/`vault` (vault aa) \| `off` |
| `AA_WM_LABEL` | — | label wallet wrapper untuk EVM |
| `AA_WM_SOL_LABEL` | — | label wallet wrapper untuk Solana |
| `VAULT_PASSWORD` | dibuat `aa init` | password vault aa (kalau mode internal) |

**Browser**

| Variabel | Default | Fungsi |
|---|---|---|
| `AA_BROWSER_ENGINE` | `chromium` | `chromium` \| `camoufox` |
| `BROWSER_HEADLESS` | `1` | `0` = tampilkan jendela (butuh Xvfb di server) |
| `BROWSER_SEPARATE_PROFILES` | `0` | `1` = profil terpisah per modul (default: satu profil `main` supaya login nyambung) |
| `BROWSER_PROXY` | — | proxy tunggal untuk kedua engine; proxy mati = launch gagal (bukan diam-diam tanpa proxy) |
| `BROWSER_PROFILE` | `main` | nama profil |
| `BROWSER_NAV_TIMEOUT_MS` / `BROWSER_TIMEOUT_MS` | internal | timeout navigasi/aksi |

**Captcha**

| Variabel | Fungsi |
|---|---|
| `CAPTCHA_PROVIDER` | `boterdrop` \| `cfsolve` \| `2captcha` \| `capsolver` |
| `CAPTCHA_API_KEY` | kunci provider |
| `CAPTCHA_BASE_URL` / `CAPTCHA_BASE_2CAP` | override endpoint solver |
| `CFSOLVE_URL` | solver Turnstile request-based (:8001) |
| `CAPTCHA_ALLOW_HCAPTCHA` | izinkan hCaptcha (default tolak kalau solver tak sanggup gambar) |

**Sosial & email**

| Variabel | Fungsi |
|---|---|
| `IMAP_HOST` / `IMAP_PORT` / `IMAP_USER` / `IMAP_PASSWORD` | `aa email otp` / `aa email link` |
| `X_BEARER_TOKEN` | `aa x search/timeline` |
| `DISCORD_USER_TOKEN` | `aa dc *` |
| `TG_API_ID` / `TG_API_HASH` / `TG_DEVICE` | `aa tg *` |
| `TG_MIN_DELAY` / `TG_MAX_FLOOD_WAIT` | jeda anti-flood |
| `SESSION_AUTOSAVE` / `SESSION_RESTORE` | simpan/pulihkan storage state antar run |
| `RADAR_LLM_*` / `GRIND_LLM_*` | model untuk radar scoring & discord grind |

**Ops/uji**

| Variabel | Fungsi |
|---|---|
| `AA_MODE` | `safe` \| `balanced` \| `turbo` (padanan `aa mode`) |
| `AA_PROGRESS_DISABLE` / `AA_PROGRESS_DIR` | matikan/tentukan direktori progres run |
| `LLM_MOCK=1` | matikan panggilan LLM di agent (uji offline) |
| `LOG_LEVEL` | `INFO` default |
| `FOUNDRY_BIN` | path `forge`/`cast` kalau tidak di PATH |
| `AA_CHAINS_HELPER` | override modul chains |
| `AA_BROWSER_LOCK` / `_WAIT` / `_DEBUG` | kunci profil antar proses (§10.6) |

### 2.3 Chain & RPC

`agent/config/policy.yaml` = sumber kebenaran: daftar chain, RPC default, batas nominal per
mode, `allow_mainnet`.

| Chain | id | testnet | RPC env override |
|---|---|---|---|
| `sepolia` | 11155111 | ya | `RPC_SEPOLIA` |
| `base-sepolia` | 84532 | ya | `RPC_BASE_SEPOLIA` |
| `arbitrum-sepolia` | 421614 | ya | `RPC_ARB_SEPOLIA` |
| `optimism-sepolia` | 11155420 | ya | `RPC_OP_SEPOLIA` |
| `monad-testnet` | 10143 | ya | `RPC_MONAD_TESTNET` |
| `solana-devnet` | — | ya | (lihat policy) |
| `base` | 8453 | tidak | — |
| `arbitrum` | 42161 | tidak | — |
| `solana` | — | tidak | — |

`aa` menolak tx/deploy/faucet ke chain yang tidak terdaftar, atau yang `allow_mainnet: false`.
Batas nominal (native) contoh mode balanced: `max_tx_native` 0.05 · `max_daily_native` 0.4 ·
`max_gas_native` 0.005–0.01. Mode `turbo` menaikkan cap (0.1 / 1.0 / 0.02) — tetap berbatas.

---

## 3. Tracker — alur data

```
messages ──screen.ts(heuristik)──► opportunities ──riset/probe/enrich──► kartu
                                       │                                   │
                                  screen_rejects                      exec_runs
```

1. **Tangkap** — `hat-poll.sh` (atau userbot) menarik pesan baru dari chat yang dipantau,
   menyimpan `messages` + link.
2. **Saring** — `src/lib/screen.ts`: heuristik tanpa LLM — gate nama sampah, gate `digest`
   (rekap harian), gate `news` (artikel blog), TLD terlarang, dedup link.
3. **Peluang** — yang lolos jadi baris `opportunities` dengan `tier` (S/A/B/C) dan `status=new`.
4. **Riset** — job `hat-research` / `hat-probe` / `hat-enrich` menambah verdict, klasifikasi
   form (wallet / form / dead / blocked), dan ringkasan.
5. **Kartu** — operator menggarap: sistem membuat project + folder workspace
   (`/…/airdrop/<slug>`) + template quest YAML (builder LLM, dengan screenshot probe).
6. **Validasi** — `hat-validate.py` menilai template tanpa membuka browser ke mainnet.
7. **Eksekusi** — kartu `acc` dijalankan `hat-exec.py` lewat `aa quest run`.

---

## 4. Mode tracker

Empat sumbu, jangan dicampur:

### 4.1 `agent_mode` — siapa yang mengemudikan eksekusi

| Mode | Arti | Efek konkret |
|---|---|---|
| `off` | mati total | `hat-exec` nol jalan, `aa-autopilot` nol jalan |
| `standby` | default aman | idem `off`; UI menampilkan `🔒 Mode Standby` |
| `semi` | manusia memilih kartu | `exec_enabled=1`, `hat-exec-gated.sh` mengeksekusi kartu berstatus `acc` |
| `auto` | agent memilih sendiri | `exec_enabled=0` (semi dikunci), `aa-autopilot.sh` yang jalan: `aa autopilot tick` |

Perpindahan `semi ⇄ auto` atomik dan saling mengunci (`UPDATE … WHERE value=<lama>`), dan
`auto` **ditolak 409** kalau `aa mode` = `turbo` atau mode tidak terbaca (yang diterima: `balanced`, `safe`).

### 4.2 `driver` — dari mana kartu auto berasal

| Nilai | Arti |
|---|---|
| `gate_scanner` | poll + `screen.ts` pada chat yang dipantau (jalur klasik) |
| `radar` | `aa radar scan` (sumber = `radar_sources`, termasuk chat tracker) |

Tujuan: **anti double-scan**. Kalau `driver=radar`, poll tidak menyaring ulang chat yang ada
di `radar_sources`.

### 4.3 Lane antrean

| Lane | Isi | Kuota |
|---|---|---|
| `card` | kartu baru (sekali jalan) | dibatasi `exec_daily_max` (default 5/hari) |
| `daily` | rutin berulang (check-in, klaim) | tanpa kuota; selalu didahulukan |

Kartu `daily` yang kena cooldown dilewati, bukan dihitung gagal.

### 4.4 Setting lain yang mengubah perilaku

| Key | Default | Arti |
|---|---|---|
| `exec_identity` | — | identity aa yang dipakai eksekutor (`aa` namespace, beda dari label wallet) |
| `exec_daily_max` | `5` | kuota kartu `card` per hari |
| `exec_fail_streak` | `0` | ≥3 → executor parkir (keluar senyap). Reset otomatis setelah 2 jam atau manual ke `0` |
| `exec_lock` | — | lock eksekusi (satu run sekaligus) |
| `auto_autoapprove` | `1` | mode auto boleh menyetujui kartu sendiri |
| `research_queue` | — | antrean riset |
| `aa_gate_scope` | `mainnet` | cermin `AA_GATE_SCOPE` yang dipakai UI |
| `llm_enabled` | `1` | saklar LLM global |
| `llm_provider` / `llm_model` | — | provider & model untuk builder/enrich/eval |
| `llm_func_screen` | `0` | LLM rescue untuk pesan yang ditolak heuristik |

---

## 5. Status kartu & arti tombol

```
new ──riset──► (researching) ──► valid ──► acc ──► running ──► done
 │                                  │                 └──► failed
 │                                  └──► needs_operator  (captcha/OTP/manual)
 └──► done (dibuang)                              └──► skip (cooldown, dilewati)
```

| Status | Arti | Aksi yang wajar |
|---|---|---|
| `new` | belum digarap | buka, baca, garap |
| `valid` | template lulus validasi | tekan masuk antrean |
| `needs_operator` | butuh tangan manusia (captcha gambar, OTP) | selesaikan manual, lalu jalankan ulang |
| `acc` | sudah masuk antrean eksekutor | tunggu `hat-exec` |
| `running` | sedang dieksekusi | jangan sentuh |
| `done` | selesai atau dipensiunkan operator | arsip |
| `failed` | gagal; alasan di `exec_runs.reason` | baca log, perbaiki template, 🔁 Rewrite |
| `skip` | dilewati (cooldown/kuota) | normal, bukan error |

Tombol penting di UI:

- **🚀 Auto** — jalankan validasi otomatis → `valid`
- **🧪 Validasi** — sub-tab agent; `POST /api/exec/validate {action:"run"}`
- **🤖 Buat template** — builder LLM menulis YAML dari halaman target
- **🔁 Rewrite** — builder menulis ulang template (atomik: backup + restore kalau gagal)
- **Masuk antrean** — `valid` → `acc`
- **✕ Batal** (lane `daily`) — **pensiunkan** kartu (`done`, outcome "dihentikan operator"); lane `card` mengembalikannya ke `new`

---

## 6. API tracker

Auth dua jalur:

- **cookie `at_auth`** — UI. Nilai = 16 byte pertama `sha256("at:<APP_PIN>:<epoch>")` → **32 hex**
  (tanpa file `data/auth-epoch` = bentuk lama `sha256("at:<PIN>")`). `POST /api/auth/revoke`
  menaikkan epoch sehingga semua cookie lama mati.
- **`Authorization: Bearer <CRON_TOKEN>`** — cron (`/api/cron/*`).

| Endpoint | Fungsi |
|---|---|
| `POST /api/login` | tukar PIN → cookie |
| `POST /api/auth/revoke` | matikan semua sesi lama |
| `GET /api/health` | status + ringkasan gate screen/exec (publik) |
| `GET/POST /api/opportunities`, `…/[id]`, `…/[id]/context` | daftar/detail/konteks kartu |
| `GET /api/projects`, `/api/projects/detail` | project & workspace |
| `GET/POST /api/tasks/[id]`, `/api/tasks/toggle` | task harian |
| `POST /api/cron/poll` | tarik + saring pesan |
| `POST /api/cron/event`, `/log`, `/log-task` | catat event/task dari cron |
| `POST /api/cron/retensi` | pemangkasan data lama |
| `GET /api/exec/status`, `/runs` | status eksekutor & riwayat |
| `POST /api/exec/queue` | masukkan kartu ke antrean |
| `POST /api/exec/run-now` | jalankan sekarang (script sama dengan cron) |
| `POST /api/exec/validate` | jalankan validator (`action=run`) / baca verdict |
| `POST /api/exec/research` | antre riset |
| `GET /api/exec/proof/[file]` | akses screenshot bukti (di dalam `proofs/`) |
| `GET/POST /api/settings/llm`, `/llm-test`, `/llm-run`, `/gate`, `/aa-llm-test` | setelan & uji |
| `GET/POST /api/aa/status`, `/mode`, `/driver`, `/radar`, `/tick`, `/autopilot`, `/autoapprove` | jembatan ke agent |
| `GET /api/aa-daily` | daftar kartu `daily` berulang |
| `POST /api/updates`, `/api/monitored-chats`, `/api/telegram/test` | operasional bot |
| `POST /api/tg-user/*` | userbot (login, dialogs, archive) |

Contoh:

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

## 7. Katalog skrip tracker (`scripts/`)

Semua one-shot, harus idempoten.

**Pipeline**
`hat-poll.sh` poll pesan → `hat-exec-gated.sh` gate (md5 + suite 44) → `hat-exec.py` eksekutor →
`hat-validate.py` validator template → `hat-build-template.py` builder YAML (LLM) →
`hat-prestate.py` deteksi halaman terminal ("sudah diklaim").

**Riset & penilaian**
`hat-research.py` riset mendalam kartu · `hat-probe.py` klasifikasi form/wallet/dead/blocked ·
`hat-enrich.py` pengayaan kartu · `hat-eval.py` penilaian tier · `hat-missions.py` misi kecil ·
`hat-screen-llm.py` rescue LLM untuk pesan yang ditolak heuristik.

**Sinkron & pemeliharaan**
`hat-updates.py` cek pembaruan · `hat-retensi.sh` + `src/lib/retensi.ts` · `prune-proofs.py` ·
`hat-backup.sh` · `aa-sync-runs.py` (tarik hasil autopilot ke kartu) · `aa-autopilot.sh`
(pemicu `aa autopilot tick` saat mode `auto`) · `hat-aa-env-sync.py` (tulis setting UI ke
`.env` agent).

**Gate & audit**
`audit-aa-home.sh` (statis: larang `~/.airdrop-agent` hardcode di `src/` selain helper, plus uji
nilai `AA_HOME`/`AA_BIN` hasil resolve) · `test-aa-home-http.sh` (perilaku: server dijalankan
dengan `HAT_AA_HOME` sementara, `/api/aa/status` wajib melaporkan angka dari home itu).

**LLM**
`provider_chain.py` (preferensi → fallback, dipakai semua script LLM) · `hat-llm-models.py`
(daftar model provider) · `llm-probe.py` / `aa-llm-probe.py` (uji semua fungsi LLM).

**Utilitas**
`hat_common.py` (helper bersama) · `hat-lesson.py` (simpan pelajaran run) ·
`gate-screen-regression.ts` (regresi screener) · `test-exec-suite.py` (**suite 44 kasus** —
gate wajib sebelum eksekusi).

Jadwal yang terbukti cukup (cron, UTC):

```
*/5  * * * * cd <abs> && ./scripts/hat-poll.sh
*/15 * * * * cd <abs> && ./scripts/hat-exec-gated.sh
*/15 * * * * cd <abs> && ./scripts/aa-autopilot.sh        # hanya relevan saat mode auto
5    1 * * * cd <abs> && python3 scripts/hat-digest.py
0    1 * * * cd <abs> && python3 scripts/hat-research.py
0 */2 * * * cd <abs> && python3 scripts/hat-probe.py
0    3 * * * cd <abs> && ./scripts/hat-retensi.sh
```

Aturan: skrip yang dijalankan cron **harus file nyata**, bukan symlink ke repo — cron
menolak path yang keluar dari direktori script.

---

## 8. Agent `aa` — dasar

```bash
export AIRDROP_HOME=<abs>/data/aa-home
agent/.venv/bin/aa doctor        # kesehatan komponen
agent/.venv/bin/aa status        # ringkas: mode, gate, identity
agent/.venv/bin/aa version
```

`aa doctor` memisahkan **gagal-wajib** dari **belum-aktif-disengaja** (captcha token-solver
ditandai opsional dan tetap `exit 0`).

### 8.1 Mode agent (`aa mode`)

Mode mengatur **kapan gate muncul**, bukan besar nominal (cap tetap berlaku):

| Mode | Perilaku |
|---|---|
| `safe` | approval code untuk **setiap** connect/sign/tx/deploy |
| `balanced` (default) | testnet di dalam cap = otomatis; mainnet + permit + kontrak tak dikenal = gate |
| `turbo` | semua di dalam cap = otomatis (hard block tetap: `allow_mainnet`, `scam_check`, cap) |

`aa mode` tanpa argumen = baca; `aa mode turbo` = set. Tracker `auto` menolak aktif kalau mode agent `turbo`
(atau tidak terbaca) — autopilot hanya jalan di `balanced`/`safe`.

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

Aksi ke domain di luar allowlist ditolak sebelum browser dibuka.

---

## 9. Gate & persetujuan operator

### 9.1 Kapan gate muncul

`policy.needs_gate(action)` dipanggil sebelum aksi berisiko: `permit`, `tx`, `deploy`,
`faucet`, `sign` tertentu — bergantung `AA_GATE_SCOPE`.

### 9.2 Alur kode 6 karakter

1. agent membuat gate (simpan `sha256(kode)`, plaintext tidak bisa dipulihkan)
2. kode dikirim ke operator: DM bot tracker (`GATE_VIA_REPORT=1`)
3. operator membalas `approve <id> <KODE>` ke bot tracker
4. tracker → `aa gate approve <id> <KODE>`
5. gate lolos; kedaluwarsa otomatis (`aa gate expire`)

```bash
aa gate list          # daftar gate
aa gate get 74        # detail
aa gate resend 74     # kirim ulang kode (kode lama mati)
aa gate reject 74
aa gate poll          # tarik balasan Telegram
```

### 9.3 `AA_GATE_SCOPE`

| Nilai | Arti |
|---|---|
| `mainnet` (default) | gate hanya untuk aksi yang menyentuh saldo mainnet |
| `semua` | gate untuk semua aksi bertanda gate, termasuk testnet |
| `mati` | gate dimatikan untuk aksi **non-mainnet** — hanya berlaku kalau `AA_GATE_OFF_ENABLE=1`; aksi mainnet tetap gate dan setiap gate yang dilewati tercatat sebagai event `gate_scope` |

Tetap terkunci walau `mati`: `check_value` (batas nominal), `allow_mainnet: false` per chain,
`scam_check=bad`, `_check_origin`, dan kill switch.

---

## 10. Agent — wallet, browser, captcha

### 10.1 Mode wallet

| `AA_WALLET_MODE` | Jalur |
|---|---|
| `wm` (default) | wrapper `wallet-management` (kunci di keystore Foundry). Kit tanpa vendor → **fail-closed** dengan pesan jelas |
| `internal` / `aa` / `vault` | vault terenkripsi aa (`VAULT_PASSWORD`) |
| `off` / `0` / `false` | tanpa wallet sama sekali (quest non-wallet saja) |

Guard connect + policy aa tetap jalan **di atas** wrapper — dua lapis, bukan pengganti.

### 10.2 Perintah wallet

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

Tanpa `--broadcast` = hanya menyiapkan/menyimulasikan.

### 10.3 Engine browser

| `AA_BROWSER_ENGINE` | Keterangan |
|---|---|
| `chromium` | default; ekstensi wallet Chrome jalan, Camoufox tidak |
| `camoufox` | Firefox-based, lolos Turnstile managed lebih sering; butuh venv `.venv-cf` |

Quest wallet **tetap** Chromium (ekstensi Chrome tidak ada di Firefox). Quest form/captcha
boleh Camoufox lewat `engine: camoufox` di template.

Kunci profil: satu proses per profil (`data/aa-home/profiles/<identity>/<profile>`). Run kedua
gagal di launch — itu sengaja (profil dipakai bersama, login tidak boleh tabrakan).

### 10.4 Captcha

| Provider | Catatan |
|---|---|
| `boterdrop` | endpoint lokal, mendukung Turnstile + hCaptcha bila solver gambar ada |
| `cfsolve` | Turnstile request-based tanpa browser (:8001), **tidak** untuk hCaptcha |
| `2captcha` / `capsolver` | berbayar |

Urutan nyata: solver in-session dulu → provider → fallback `cfsolve`. hCaptcha **image
challenge** belum bisa otomatis; kartu diparkir `needs_operator`.

### 10.5 Identity & profil

```bash
aa identity new <label> [--wallets 1] [--with-email] [--persona …] [--proxy …]
aa identity list | show <id> | clone <src> <baru> | rm <id> | set <id> <field> <value>
aa identity rm  # arsip, bukan hapus kunci
```

Identity ≠ label wallet. `exec_identity` (tracker) memilih identity aa; `AA_WM_LABEL` memilih
label wallet wrapper.

### 10.6 Lock browser

Profil aa memakai satu lock (`data/aa-home/autopilot.lock`, pola `fcntl`, mati bersama proses).
`_clear_stale_lock()` **sengaja** tidak menghapus SingletonLock selama pid pemiliknya hidup —
kalau run kedua gagal launch, cek proses lama dulu, jangan hapus lock.

---

## 11. Agent — katalog perintah

Dikelompokkan; jalankan `<perintah> --help` untuk argumen penuh.

**Inti** `init` · `doctor` · `status` · `version` · `mode` · `kill` · `unkill` · `events`

**Gate & izin** `gate list|scope|approve|reject|poll|expire|get|resend` · `allow add|list|rm`

**Identity** `identity new|clone|list|show|rm|set`

**Wallet & tanda tangan** `wallet new|list|balance|send|sol-send|import|approve` ·
`sign message|typed` · `vault export|import|count|password`

**Email** `email add|otp|link|gmail-login|gmail-signup`

**Quest** `quest new|import|list|show|validate|due|remove|probe|run|reap`

**Testnet** `testnet status|faucets|claim|deploy|campaign|estimate`

**Rutin** `daily status|plan|run`

**Radar** `radar scan|latest|kinds|clear|sources|add|rm`

**Autopilot** `autopilot plan|status|tick|run|daemon`

**Sosial** `tg login|verify|me|join|follow` · `x login|status|follow|unfollow|post|like|repost|search|timeline` ·
`dc login|status|servers|progress|channels|follow|grind|read|send|react` ·
`social login|check|warm|status|detect|link` · `session status|save|restore|warm|check`

**Cloudflare** `cf status|assist|clear`

**Lain** `ext list|install|remove` · `browser` · `mcp` · `vault`

Contoh yang sering dipakai:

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

## 12. Agent — siklus quest

### 12.1 Bentuk template YAML

Paket ini mengirim **20 contoh template quest** di `agent/config/quests/` (format + alur, tanpa
identitas/wallet — semua lewat placeholder). Contoh bisa lapuk kalau situsnya berubah: probe dulu
sebelum run. Template baru: `aa quest probe <url>` lalu `aa quest new <id> <url> --gen`.

Kunci yang diterima (`KNOWN_KEYS`): `id` `name` `url` `chain` `platform` `project` `score`
`tags` `notes` `engine` `budget` `gate` `verify` `steps` `done_markers` `blocked_markers` `daily`
`cooldown_hours` `max_fail` `backoff` `step_timeout` `step_attempts` `allow_llm_retry`
`no_screenshot`. Identity **tidak** ditulis di template — dipilih saat `aa quest run --identity`.

`budget:` (opsional) = cap ERC20 per kartu: `{approve_max: auto}` → baseline dipelajari dari
run pertama yang di-ACC operator (auto sampai 1.5×, TTL 30 hari); `{approve_max: 2}` → batas
tetap 2 unit; `{token: "0x…"}` → template hanya berwenang untuk token itu. Cap chain di
`policy.yaml` tetap plafon dan tidak bisa dilewati template.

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

| `verify` | Arti |
|---|---|
| `auto` | putuskan dari jejak run |
| `none` | tanpa verifikasi |
| `tx` | wajib receipt tx nyata |
| `proof` | wajib custom step melaporkan `verified` |
| `{selector}` / `{js}` | elemen/ekspresi harus muncul; `timeout` opsional |

Verifikasi terakhir penting: `tx`/`proof` butuh bukti nyata, bukan sekadar tombol terklik.
`done_markers`/`blocked_markers` mendeteksi halaman terminal ("sudah diklaim", "closed").

### 12.2 Verb langkah (36)

`goto` `click` `click_optional` `click_topmost` `fill` `form` `wallet` `switch` `follow`
`like` `retweet` `post` `join` `react` `type` `press` `select` `scroll` `wait` `sleep_rand`
`assert_text` `screenshot` `eval` `faucet` `tx` `deploy` `checkin` `manual` `dismiss`
`accept_terms` `dismiss_overlays` `upload` `sign` `api` `if_text` `back`

Tidak ada `navigate`/`wait_for`/`sleep` — pakai `goto`, `wait`, `sleep_rand`.

### 12.3 Custom step

`data/aa-home/steps/<nama>.py`:

```python
async def run(browser, val, ctx):
    # val = nilai di YAML, ctx = konteks run (identity, wallet, log)
    return {"ok": True, "note": "..."}
```

Contoh terpasang: `email_otp` (ambil kode via IMAP, isi field, kode tidak pernah di-log).

### 12.4 Bukti & verdict

Setiap run menulis `exec_runs` + `exec_steps` + screenshot. `hat-exec.py` menilai bukti
(`proof_qa`, vision opsional) sebelum menandai `done`; screenshot yang tidak menampilkan
elemen bukti = `failed`, bukan `done`.

### 12.5 Pelajaran (lessons)

`hat-lesson.py` menyimpan catatan run (`lessons.jsonl`) dan menyuntik ringkasannya ke prompt
builder berikutnya. `HAT_LESSON=0` mematikannya (dipakai suite uji).

---

## 13. Agent — testnet, faucet, deploy, campaign

```bash
aa testnet status                       # chain terdaftar + saldo
aa testnet faucets --chain base-sepolia
aa testnet claim --chain base-sepolia   # ambil faucet (sering butuh captcha/browser)
aa testnet deploy --chain sepolia --kind erc20
aa testnet campaign --chain base-sepolia --name demo --rounds 3
aa testnet estimate --chain sepolia --name demo
```

Aturan: mainnet terkunci (`allow_mainnet: false`). Deploy/campaign tetap kena gate kalau
`AA_GATE_SCOPE=mainnet` tidak berlaku untuk chain testnet — jadi cek `policy.yaml` sebelum
menyalahkan kode.

---

## 14. Agent — radar, autopilot, daily

```bash
aa daily plan                 # rencana rutin hari ini
aa daily run --identity <id>  # jalankan rutin
aa radar scan                 # cari peluang (LLM scoring opsional)
aa radar latest --min-score 70
aa radar sources | add <kind> --trust 0.8 | rm <kind>
aa autopilot plan             # apa yang akan dilakukan
aa autopilot tick --headful   # satu putaran
aa autopilot status
```

Mode tracker `auto` memakai `aa-autopilot.sh` → `aa autopilot tick`; `aa-sync-runs.py`
menarik hasil run jadi update kartu.

Autopilot **default mati** (`agent/config/autopilot.yaml: enabled: false`) — kit tidak boleh
farming sendiri setelah dipasang. Nyalakan setelah instalasi terbukti jalan: ubah
`enabled: true`, lalu `aa autopilot plan` untuk melihat rencananya sebelum `tick`.

---

## 15. Troubleshooting

| Gejala | Sebab nyata | Perbaikan |
|---|---|---|
| `GATE OK` tidak muncul, script keluar tanpa output | `agent_mode` = `standby`/`off` | set `semi` |
| `hat-exec` keluar diam-diam | `exec_fail_streak ≥ 3` (parkir) | reset ke `0`; TTL 2 jam juga melepas sendiri |
| `wallet wrapper tidak ada` | kit tanpa vendor + `AA_WALLET_MODE=wm` | `AA_WALLET_MODE=internal` |
| `suite butuh PIL` | `python3-pil` belum ada | `apt install python3-pil` |
| `script path resolves outside the scripts directory` | script cron berupa symlink | ganti dengan salinan nyata + `chmod 755` |
| Turnstile terus gagal di Chromium | engine tidak cocok | `AA_BROWSER_ENGINE=camoufox` + `.venv-cf` |
| Quest wallet gagal di Camoufox | tidak ada ekstensi wallet | pakai `chromium` |
| launch browser kedua gagal | profil sedang dipakai proses lain | cek ps, jangan hapus lock |
| `AA_GATE_SCOPE=mati diabaikan` | `AA_GATE_OFF_ENABLE` belum `1` | set eksplisit, sadar risikonya |
| hCaptcha image challenge | solver belum bisa gambar | parkir `needs_operator` |
| `/api/exec/*` balas 401 | cookie `at_auth` lama (epoch naik) | login ulang |
| Kartu `done` padahal gagal | bukti dinilai lolos | cek `exec_runs.evidence_json` |
| Halaman UI masih versi lama setelah update | `next-server` memegang build lama | restart proses setelah `npm run build` |
| Tab Agent kosong / data Agent milik host lain | route `/api/aa/*` tidak memakai `HAT_AA_HOME` (bug A1, sudah dipatch) — muncul lagi kalau ada route baru yang hardcode | jalankan `bash scripts/audit-aa-home.sh` + `bash scripts/test-aa-home-http.sh`; helper resmi `src/lib/aaHome.ts` |

---

## 16. Keamanan & data

- Nilai yang harus dilindungi: `.env.local`, `data/aa-home/.env`, keystore wallet,
  `data/aa-home/data/state.sqlite3`, `data/aa-home/proofs/`.
- `data/` seluruhnya di `.gitignore` — tidak pernah masuk repo.
- Kode gate disimpan sebagai hash; plaintext hanya ada di DM operator.
- `check_value`, `allow_mainnet`, `scam_check`, allowlist domain, dan kill switch **tidak**
  bisa dimatikan oleh `AA_GATE_SCOPE`.
- Backup: `scripts/hat-backup.sh`; yang perlu disalin = dua database +
  `proofs/` + `.env` agent.

---

## 17. Checklist verifikasi (jalankan setelah pasang/ubah)

```
[ ] ./setup.sh --check                  → semua OK
[ ] curl /api/health                    → ok:true
[ ] aa doctor                           → nol gagal wajib
[ ] HAT_GATE_ONLY=1 ./scripts/hat-exec-gated.sh → GATE OK
[ ] HAT_LESSON=0 python3 scripts/test-exec-suite.py -v → 44/44 lolos
[ ] bash scripts/audit-aa-home.sh          → aa-home OK
[ ] bash scripts/test-aa-home-http.sh      → aa-home http OK (butuh `npm run build`)
[ ] agent_mode sesuai niat (standby untuk diam)
[ ] aa gate scope                       → mainnet (default)
[ ] aa wallet balance --identity <id>   → RPC hidup
[ ] satu quest --dry                    → rencana masuk akal
[ ] satu quest kecil nyata              → verdict + bukti screenshot
```

---

## 18. Rujukan silang

- [`README.md`](README.md) — instalasi, verifikasi, konfigurasi, cron, troubleshooting
- `agent/docs/` — catatan agent (deploy tanpa browser, step kustom)
- `src/lib/db.ts` — skema nyata; kalau dokumen ini dan skema berbeda, **skema menang**
