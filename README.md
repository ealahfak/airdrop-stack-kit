# Airdrop Stack — Tracker + Agent

> ⚠️ **Baca dulu.** Kit ini **menjalankan browser dan menandatangani transaksi** dari wallet
> yang Anda siapkan sendiri. Mulai dari **testnet**, pakai **wallet terpisah** (jangan seed
> utama), ganti **PIN** yang dibuat `setup.sh` sebelum tracker dipakai, dan **jangan isi dana
> besar**. Mainnet terkunci (`allow_mainnet: false`). Status: **beta** — lihat `SECURITY.md`
> dan `CHANGELOG.md`.

Satu repo, dua komponen yang saling bicara:

- **tracker** (`src/`, `scripts/`, Next.js + SQLite) — screening peluang dari pesan Telegram,
  papan kartu kerja, UI + API, validasi kartu, notifikasi.
- **agent `aa`** (`agent/`, Python + Playwright) — tangan yang mengeksekusi: buka browser,
  jalankan langkah template, wallet, screenshot bukti.
- **titik sambung** — tracker memanggil `agent/.venv/bin/aa` lewat variabel `HAT_AA_*`
  yang ditulis `setup.sh` ke `.env.local`.

```
Telegram ─► hat-poll.sh ─► screen.ts ─► opportunities ─► kartu (UI)
                                                          │
                                        🧪 Validasi ──────┤ verdict ready
                                                          ▼
                            hat-exec-gated.sh ─► hat-exec.py ─► aa quest run
                                                          │
                                        verdict + bukti ──┴─► exec_runs / UI
```

---

## Isi repo

| Path | Isi |
|---|---|
| `setup.sh` | installer satu perintah (idempoten) + `--check` |
| `src/` | aplikasi Next.js: UI, 41 route API, `src/lib/*` |
| `scripts/` | poll, screener LLM, riset/probe/enrich, builder template, validator, executor + gate-nya |
| `agent/` | paket `aa` lengkap (kode + `install.sh` + config default: `policy.yaml`, `autopilot.yaml`, `providers.yaml`) |
| `config/quests/` | template quest hasil builder — **kosong** saat install (hanya `.gitkeep`) |
| `public/` | ikon + manifest PWA |
| `.github/workflows/ci.yml` | gate di runner bersih: build, gate aa-home, suite eksekutor |

Data runtime **tidak** ada di repo: `data/`, `.env.local`, `node_modules/`, `.next/`,
venv agent, dan `__pycache__` semuanya `.gitignore`.

---

## Prasyarat

| Komponen | Versi | Untuk |
|---|---|---|
| Node.js | >= 20 (diuji 24) | tracker (`better-sqlite3` butuh build native) |
| Python | >= 3.11 | agent + sebagian script tracker |
| build-essential | — | kompilasi `better-sqlite3` |
| sqlite3 (CLI) | — | dibaca gate eksekutor (`hat-exec-gated.sh`) |
| python3-yaml, python3-requests, python3-pil | — | script tracker memakai `/usr/bin/python3`, bukan venv |

```bash
sudo apt install -y build-essential python3 python3-venv sqlite3 python3-yaml python3-requests python3-pil
```

Distribusi lain: paket yang sama lewat package manager masing-masing
(`dnf`, `pacman`, atau `brew install node python sqlite3`).

---

## 1. Instalasi satu perintah

```bash
git clone https://github.com/ealahfak/airdrop-stack-kit.git airdrop
cd airdrop
./setup.sh
```

`setup.sh` berjalan berurutan dan **aman diulang**:

1. cek prasyarat (`node`, `npm`, `python3`, folder `agent/`)
2. `npm ci` (fallback `npm install`) → `npm run build`
3. `agent/install.sh --no-browser` → venv `agent/.venv` + dependency (tanpa unduh Chromium)
4. `aa init --random-vault-password` dengan `AIRDROP_HOME=data/aa-home`
5. tulis `AA_WALLET_MODE=internal` ke `data/aa-home/.env` — kit ini tidak mem-bundle
   `wallet-management`, dan mode wallet default (`wm`) akan fail-closed tanpa wrapper itu
6. buat `.env.local` dari `.env.example`, lalu tambahkan path absolut `HAT_AA_CWD`,
   `HAT_AA_BIN`, `HAT_AA_CF_BIN`, `HAT_AA_HOME`, `HAT_DB`, `HAT_PROOF_DIR`

Waktu ukur di VPS 6 vCPU: **~3m30s** (npm ci + build + venv + dependency).

Chromium tidak diunduh installer (hemat ~150 MB). Unduh saat butuh:

```bash
agent/.venv/bin/python -m playwright install chromium
agent/.venv/bin/python -m playwright install-deps chromium   # butuh root
```

---

## 2. Verifikasi (jalankan, jangan diasumsikan)

```bash
./setup.sh --check
# → ✓ node_modules ✓ .next ✓ agent venv ✓ aa home ✓ .env.local → "SIAP."
```

```bash
npm start -- -p 3112 &
curl -s localhost:3112/api/health
# → {"ok":true,"service":"airdrop-tracker",...}
curl -s -o /dev/null -w '%{http_code}\n' localhost:3112/api/opportunities
# → 401 (tanpa cookie) — auth hidup
```

```bash
agent/.venv/bin/aa doctor
# → {"ok": true, ..., "summary": "N/M OK"}   (cek python/browser/wallet/RPC; N<M normal di home baru)
```

```bash
sqlite3 data/airdrop.db "INSERT INTO settings(key,value) VALUES('agent_mode','semi')
  ON CONFLICT(key) DO UPDATE SET value='semi';"
HAT_GATE_ONLY=1 ./scripts/hat-exec-gated.sh
# → "GATE OK — mode uji (HAT_GATE_ONLY=1), eksekusi dilewati."
```

`HAT_GATE_ONLY=1` menjalankan **suite 44 kasus** (`scripts/test-exec-suite.py`) tanpa
menyentuh kartu. Run pertama ~11 menit; run berikutnya melewati suite selama md5 kode gate
belum berubah (stamp di `data/cron/_gate/suite-stamp`). Paksa ulang: `HAT_GATE_FORCE=1`.

---

## 3. Instalasi manual (tanpa `setup.sh`)

```bash
npm ci && npm run build
( cd agent && ./install.sh --no-browser )
AIRDROP_HOME=$PWD/data/aa-home agent/.venv/bin/aa init --random-vault-password
printf 'AA_WALLET_MODE=internal\n' >> data/aa-home/.env
cp .env.example .env.local     # lalu isi APP_PIN + CRON_TOKEN (§4)
```

Tambahkan sendiri ke `.env.local` (path **absolut**):

```
HAT_AA_CWD=<abs>/agent
HAT_AA_BIN=<abs>/agent/.venv/bin/aa
HAT_AA_CF_BIN=<abs>/agent/.venv-cf/bin/python
HAT_AA_HOME=<abs>/data/aa-home
HAT_DB=<abs>/data/airdrop.db
```

---

## 4. Konfigurasi

### 4.1 Tracker — `.env.local`

| Variabel | Wajib | Fungsi |
|---|---|---|
| `APP_PIN` | ya | PIN login UI. Cookie `at_auth` = 32 hex pertama `sha256("at:<PIN>")`; ganti PIN = cookie lama mati. `setup.sh` mengisi 6 digit acak |
| `CRON_TOKEN` | ya | Bearer untuk `/api/cron/*` (poll, event, log, retensi). `setup.sh` mengisi 32 hex acak |
| `TELEGRAM_BOT_TOKEN` | ya (kalau pakai notif) | bot pembaca channel + pengirim notifikasi |
| `TELEGRAM_CHAT_ID` | ya (kalau pakai notif) | tujuan notifikasi |
| `TELEGRAM_THREAD_ID` | tidak | topic id kalau tujuan berupa forum |
| `TELEGRAM_ALLOWED_ID` | tidak | batasi perintah bot ke satu user id |
| `HAT_AA_BIN` / `HAT_AA_CWD` / `HAT_AA_HOME` | ya | diisi `setup.sh`; `aa` dipanggil lewat path ini, bukan PATH |
| `HAT_AA_CF_BIN` | tidak | python venv `.venv-cf` untuk engine Camoufox |
| `HAT_DB` | tidak | override path DB (default `<repo>/data/airdrop.db`) |
| `HAT_REPO_DIR` | tidak | root repo kalau proses dijalankan dari cwd lain |
| `TG_API_ID` / `TG_API_HASH` | tidak | userbot Telegram untuk arsip pesan channel |

### 4.2 Agent — `data/aa-home/.env`

Tiga yang wajib kalau gate mau jalan lewat Telegram:

| Variabel | Fungsi |
|---|---|
| `TG_REPORT_BOT_TOKEN` | bot pengirim kode gate — **harus bot yang sama** dengan `TELEGRAM_BOT_TOKEN` tracker |
| `TG_OWNER_USER_ID` | tujuan DM kode gate |
| `GATE_VIA_REPORT` | `1` = kode lewat bot tracker (default), `0` = lewat bot lain |

Sisanya opsional, dikelompokkan: wallet (`AA_WALLET_MODE`, `VAULT_PASSWORD`),
browser (`AA_BROWSER_ENGINE`, `BROWSER_HEADLESS`, `BROWSER_PROXY`), captcha
(`CAPTCHA_PROVIDER`, `CAPTCHA_API_KEY`), sosial/email (`IMAP_*`, `X_BEARER_TOKEN`,
`TG_API_*`), RPC (`RPC_SEPOLIA`, `RPC_BASE_SEPOLIA`, …). Daftar lengkap ada di
`agent/config/env.example`.

`AA_GATE_SCOPE` = `mainnet` (default: gate hanya untuk aksi mainnet) · `semua` · `mati`
(butuh `AA_GATE_OFF_ENABLE=1`). `mati` **tidak** melewatkan aksi mainnet — mainnet selalu
gate, dan tiap gate yang dilewati dicatat sebagai event `gate_scope`.

Budget per kartu (opsional, di template quest): `budget: {approve_max: auto}` membuat cap
ERC20 mengikuti template — baseline dipelajari dari run pertama yang di-ACC operator, lalu
auto sampai 1.5× baseline (TTL 30 hari). Cap chain `max_tx_token`/`max_daily_token` tetap
plafon. `approve_max: <angka>` memperketat tanpa baseline. Detail:
`docs/internal/RANCANGAN-budget-fleksibel-20261216.md`.

Perubahan perilaku (audit 16 Des): `approve` tanpa amount (max uint256) ditolak — kecuali
`AA_ALLOW_UNLIMITED_APPROVAL=1`; `setApprovalForAll` butuh `AA_ALLOW_OPERATOR_APPROVAL=1`
**dan** gate; ERC20 approve/transfer dibatasi `max_tx_token`/`max_daily_token` di
`policy.yaml` (default 1 / 10 unit token). `agent/config/autopilot.yaml` default **mati** —
nyalakan sendiri setelah instalasi terbukti jalan.

### 4.3 Chain & RPC

`agent/config/policy.yaml` = sumber kebenaran (`allow_mainnet: false` default).

| Chain | id | Testnet | Override RPC |
|---|---|---|---|
| `sepolia` | 11155111 | ya | `RPC_SEPOLIA` |
| `base-sepolia` | 84532 | ya | `RPC_BASE_SEPOLIA` |
| `arbitrum-sepolia` | 421614 | ya | `RPC_ARB_SEPOLIA` |
| `optimism-sepolia` | 11155420 | ya | `RPC_OP_SEPOLIA` |
| `monad-testnet` | 10143 | ya | `RPC_MONAD_TESTNET` |
| `solana-devnet` | — | ya | `RPC_SOL_DEVNET` |
| `base` / `arbitrum` / `solana` | — | tidak | diblokir selama `allow_mainnet: false` |

Batas nominal per tx/hari per mode ada di file yang sama (`balanced` vs `turbo`).

---

## 5. Eksekutor: `agent_mode` + `exec_enabled`

Eksekutor punya **dua** saklar. Keduanya harus hidup; kalau salah satu mati, cron keluar
`rc=0` **tanpa output** — terlihat seperti "tidak ada kerja", bukan error.

| Saklar | Default | Nyalakan |
|---|---|---|
| `agent_mode` | `standby` | UI: Setelan → Mode Agent → Semi · atau `sqlite3 data/airdrop.db "INSERT INTO settings(key,value) VALUES('agent_mode','semi') ON CONFLICT(key) DO UPDATE SET value='semi';"` |
| `exec_enabled` | `0` | UI: tab **Agent** → panel "⚙️ Executor" → **Nyalakan executor** (menulis `exec_enabled=1`) · atau SQL (lihat di bawah) |

Lewat UI, memilih mode **Semi** sudah otomatis menulis `exec_enabled=1`; sebaliknya
`auto`/`standby`/`off` menulis `0`. Yang perlu hati-hati hanya jalur SQL manual: set dua-duanya.

Setelan lain yang sering perlu (tabel `settings`, ditulis lewat
`POST /api/settings/llm` atau langsung DB):

| Key | Default | Fungsi |
|---|---|---|
| `exec_identity` | `executor1` | label identity `aa` yang dipakai mengeksekusi |
| `exec_daily_max` | `5` | batas kartu per hari |
| `wm_label` | `executor1` | label wallet (kalau `AA_WALLET_MODE=wm`) |

`scripts/hat-exec-gated.sh` **sengaja terkunci** selama `agent_mode != semi`
(ia mencetak `🔒 Mode Standby — executor semi terkunci` lalu `exit 0`).
Dengan `agent_mode=semi` tapi `exec_enabled=0`, ia juga diam — bedanya di sini tidak ada
baris apa pun yang dicetak.

```bash
# UI: Setelan → Mode Agent → Semi, lalu tab Agent → Nyalakan executor
# atau langsung DB:
sqlite3 data/airdrop.db "INSERT INTO settings(key,value) VALUES('agent_mode','semi')
  ON CONFLICT(key) DO UPDATE SET value='semi';"
sqlite3 data/airdrop.db "INSERT INTO settings(key,value) VALUES('exec_enabled','1')
  ON CONFLICT(key) DO UPDATE SET value='1';"
```

Urutan yang dijalankan gate tiap tick:

1. mode harus `semi` (mode `auto` = driver autopilot yang pegang, mutual exclusion)
2. drift check `hat-exec.py`, `hat_common.py`, `aa-sync-runs.py` (repo vs salinan)
3. `scripts/audit-aa-home.sh` — pastikan kode tidak kembali hardcode `$HOME/.airdrop-agent`
4. suite `test-exec-suite.py` (hanya kalau md5 kode gate berubah)
5. baru `hat-exec.py`: satu kartu `status='acc'` per tick, verdict + bukti ditulis balik

Gate 6: folder template di home agent masih kosong → executor berhenti dengan
`🚨 nol template kebaca`. Paket ini mengirim **20 contoh** di `agent/config/quests/`; impor satu
lalu validasi (contoh bisa lapuk, probe dulu):

```bash
agent/.venv/bin/aa quest import agent/config/quests/dow-points.yaml
agent/.venv/bin/aa quest probe https://app.dowprotocol.com/points --identity <id>
agent/.venv/bin/aa quest validate dow-points
```

Template baru dari halaman hidup: `aa quest new <id> <url> --gen`.

Alur kartu: `new` → digarap → **🧪 Validasi** (`hat-validate.py`: chain, prestate, wallet,
mainnet gate) → `valid` → **🚀 masuk antrean** (`acc`) → dieksekusi → `done` atau diparkir
(`needs_operator`, mis. captcha/OTP).

---

## 6. Menjalankan

```bash
npm start                       # tracker :3000 (atau `npm start -- -p 3112`)
agent/.venv/bin/aa doctor       # cek agent kapan saja
```

Jadwal contoh (ganti `<abs>` = path repo; script memakai path relatif, jadi `cd <abs>` wajib):

```
*/5   * * * *  cd <abs> && ./scripts/hat-poll.sh
*/15  * * * *  cd <abs> && ./scripts/hat-exec-gated.sh
*/30  * * * *  cd <abs> && python3 scripts/hat-research.py
*/30  * * * *  cd <abs> && python3 scripts/hat-enrich.py
5     1 * * *  cd <abs> && python3 scripts/hat-digest.py
0     3 * * *  cd <abs> && ./scripts/hat-backup.sh
```

Notifikasi hanya terkirim kalau `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID` terisi; tanpa itu
semua job tetap jalan dan output-nya berhenti di stdout cron.

systemd: template unit agent ada di `agent/templates/systemd/airdrop-agent.service`.
Timer tracker tidak disediakan — pakai cron di atas.

---

## 7. Data & backup

| Path | Isi |
|---|---|
| `data/airdrop.db` | peluang, kartu, project, task, settings, exec_runs |
| `data/aa-home/data/state.sqlite3` | state agent: identity, wallet, quest cache, gate |
| `data/aa-home/proofs/` | screenshot bukti eksekusi |
| `data/cron/_gate/` | log suite + stamp gate |
| `data/backups/` | hasil `scripts/hat-backup.sh` |

Backup ketiganya secara rutin; semuanya `.gitignore` dan tidak pernah masuk repo.
`VAULT_PASSWORD` di `data/aa-home/.env` wajib disimpan terpisah — tanpa itu wallet/sesi
di vault agent tidak bisa dibuka.

---

## 8. Update

```bash
git pull
npm ci && npm run build
( cd agent && ./install.sh --no-browser )   # lewati kalau agent tidak berubah
./setup.sh --check
```

Setelah `npm run build`, **restart** proses Next.js — proses lama tetap memegang build lama.

---

## 9. Keamanan

- Rahasia tinggal di `.env.local`, `data/aa-home/.env`, vault agent, dan keystore wallet —
  semuanya di luar git. Jangan pernah commit.
- `APP_PIN` + `CRON_TOKEN` dibuat acak oleh `setup.sh`; `./setup.sh --check` **gagal** kalau
  masih contoh/kosong atau permission `.env.local` / `data/airdrop.db` / `data/aa-home/.env`
  bukan `600` (`data/` = `700`).
- **PIN wajib diganti manual** setelah `setup.sh` (`APP_PIN` di `.env.local`). Selama PIN masih
  PIN buatan setup, `--check` terus memperingatkan (dibandingkan lewat hash `APP_PIN_AUTO_SHA`;
  PIN tidak pernah dicetak).
- Sesi userbot Telegram disimpan terenkripsi di `data/tg-session.enc` (AES-256-GCM, kunci =
  `sha256(CRON_TOKEN)`, mode 600) — bukan plaintext di tabel `settings`.
- UI/API hanya untuk localhost atau di balik reverse proxy ber-TLS. `/api/cron/*` dan
  `/api/exec/*` memakai Bearer/cookie; `/api/health` sengaja publik.
- Gate mainnet (`AA_GATE_SCOPE=mainnet`) mengirim kode 6 karakter ke DM operator; tanpa
  `approve <id> <KODE>` aksi mainnet tidak jalan. `allow_mainnet: false` di `policy.yaml`
  tetap menang atas semuanya.

---

## 10. Troubleshooting

| Gejala | Sebab | Fix |
|---|---|---|
| `🔒 Mode Standby` tiap tick | `agent_mode` belum `semi` | set `semi` (§5) |
| `🚨 GATE hat-exec GAGAL` | suite 44 kasus gagal | baca `data/cron/_gate/exec-suite-<tgl>.log` |
| Tab Agent kosong / identity asing | `HAT_AA_HOME` kosong → jatuh ke `$HOME/.airdrop-agent` | jalankan `./setup.sh` lalu restart server |
| `... gagal verifikasi` saat validasi kartu | `HAT_AA_BIN` kosong / `aa` tidak di PATH | isi `.env.local` (`setup.sh` otomatis) |
| Wallet menolak semua aksi | `AA_WALLET_MODE=wm` tapi wrapper tidak ada | `AA_WALLET_MODE=internal` (default kit) |
| Quest berhenti di captcha | solver tidak dikonfigurasi | isi `CAPTCHA_PROVIDER` + key, atau selesaikan manual (kartu diparkir) |
| `aa` tidak menemukan browser | Chromium belum diunduh | `agent/.venv/bin/python -m playwright install chromium` |
| Kartu tetap "menunggu" padahal cron sukses | `HAT_DB`/cwd salah | jalankan script dari root repo (`cd <abs>`) |

---

## 11. Katalog script penting (`scripts/`)

| Script | Fungsi |
|---|---|
| `hat-poll.sh` | tarik pesan → `/api/cron/poll` → screener |
| `hat-screen-llm.py` | penyelamat kartu yang ditolak heuristik (opsional, butuh LLM) |
| `hat-research.py` / `hat-probe.py` / `hat-enrich.py` | riset kartu, klasifikasi halaman, enrich |
| `hat-build-template.py` | bangun template YAML dari halaman (builder LLM, opsional) |
| `hat-validate.py` | gate validasi kartu (chain, prestate, wallet, mainnet) |
| `hat-exec-gated.sh` → `hat-exec.py` | executor: satu kartu per tick + suite penjaga |
| `hat-eval.py` / `hat-missions.py` | evaluasi keluaran LLM, deteksi misi harian |
| `hat-digest.py` | digest harian ke Telegram |
| `hat-backup.sh` / `hat-retensi.sh` / `prune-proofs.py` | backup DB, retensi pesan, arsip bukti |
| `aa-autopilot.sh` / `aa-sync-runs.py` | driver mode `auto` (agent jalan sendiri) |
| `audit-aa-home.sh` / `test-aa-home-http.sh` / `test-exec-suite.py` | gate (dipakai CI) |

---

## Lisensi

MIT — lihat [LICENSE](LICENSE). Paket `agent/` membawa LICENSE sendiri (MIT).

Dokumentasi: [`PANDUAN.md`](PANDUAN.md) (referensi lengkap: alur data, semua mode, env,
status kartu, gate, wallet/browser/captcha, siklus quest, troubleshooting).
Paket agent: [`agent/docs/`](agent/docs) dan [`agent/README.md`](agent/README.md).
