# RANCANGAN — Perbaikan P0 hasil audit 16 Desember 2026

Status: **DIEKSEKUSI 16 Des 2026** — Grup 1 (agent) + Grup 2 (kit) selesai, bukti di §7.
Objek: `ealahfak/airdrop-stack-kit` @ `ca9336f` (241 file). Sumber temuan: audit eksternal
16 Des, yang sudah **diverifikasi ulang** ke kode (bukan diterima apa adanya). Nomor baris
di bawah = posisi nyata di `ca9336f`.

Cara pakai: kerjakan grup 1 → grup 2 → uji negatif → suite 44/44 → install bersih → push.
Jangan mencampur grup 1 dan grup 2 dalam satu langkah verifikasi: kalau suite merah, sumbernya
harus jelas.

---

## 0. Yang SUDAH beres (jangan diulang)

| Item | Bukti |
|---|---|
| 20 template quest dikembalikan, bersih | `agent/config/quests/*.yaml` + README; 20/20 `aa quest validate` → `valid:true` |
| `exec_lock` hilang di DB baru | `scripts/hat-exec.py` `INSERT OR IGNORE` sebelum klaim lock |
| `setup.sh` mengisi kunci `HAT_*` kosong | `aa status` di salinan bersih: `aa_mode=balanced`, `wallet_mode=internal` |
| DB default relatif → absolut | `scripts/hat-exec.py`/`scripts/hat_common.py` pakai `_REPO/data/airdrop.db` |
| Rujukan yatim `agents/`, `AGENTS.md`, `SKILL.md` | dihapus dari `agent/README.md`, `agent/docs/GUIDE.md` |
| Brand host di permukaan publik | `/api/health` = `airdrop-tracker`; manifest/judul/login netral |
| Unit systemd hardcoded di `agent/aa/gates.py` | `AA_TRACKER_UNIT` (default `airdrop-tracker`) |
| Route proof traversal | **aman** (basename + regex `.png` + prefix check) |

---

## 1. Grup 1 — agent: dana & gate (P0 #1–#4)

### 1.1 `agent/aa/wallet/send.py` — unlimited approval

- `:195` `amount = 2 ** 256 - 1` bila `amount=None`; `:127` hanya `log.info("... (allowed,
  flagged)")`. Bertentangan dengan docstring `agent/aa/policy.py` yang menyiratkan penolakan.
- `:26,52,69` `setApprovalForAll` didekode tapi tidak diperlakukan khusus.
- `policy.check_value()` (policy.py:98–115) hanya cap **value native + gas**; transfer/approve
  ERC20 (`value_wei=0`) tidak dibatasi jumlah token.

Rencana:
1. `approve(amount=None)` → **raise `Denied`** dengan pesan jelas. Bypass eksplisit:
   `AA_ALLOW_UNLIMITED_APPROVAL=1` (per-run, dicatat sebagai event `approval`).
2. `setApprovalForAll(approved=true)` → wajib gate (`gates.require("approval", ...)`) dan
   default ditolak bila `AA_ALLOW_OPERATOR_APPROVAL != "1"`.
3. Cap token: `policy.check_token_amount(chain, token, amount, wallet)` + setting baru
   `max_tx_token` / `max_daily_token` (default: `max_tx_token = 10**decimals` derajat 0 → 1 unit
   penuh; dokumentasikan cara menaikkan). Dihitung dari `db.spent_today(chain, wallet, token)`.
4. `send_erc20`/`approve` memanggil cap itu sebelum tanda tangan.

Uji negatif wajib:
- `approve(amount=None)` → `Denied` (tanpa bypass).
- `approve(amount=None)` + `AA_ALLOW_UNLIMITED_APPROVAL=1` → lolos, ada event.
- transfer ERC20 > `max_tx_token` → `Denied`.

### 1.2 `agent/aa/browser/guards.py` — hash payload terpotong

- `:275` (EVM) dan `:463` (Solana) membangun payload gate dengan `data[:4000]` /
  `base64(...)[:4000]`, lalu `gates._hash(payload)` (gates.py:21) menghash **versi terpotong**.
  Dua tx identik di 4000 karakter pertama = approval yang sama.

Rencana:
1. Buang `[:4000]` dari payload yang di-hash. Payload penuh; yang dipotong hanya pada
   **ringkasan** (`summary`/`gates.create` teks) supaya pesan Telegram tetap pendek.
2. Tambah field `data_len` + `data_sha256` di payload untuk jejak, dan tampilkan di ringkasan.

Uji negatif wajib:
- dua payload dengan `data` identik 4000 char pertama, beda sesudahnya → `_hash` berbeda,
  gate pertama tidak meng-approve yang kedua.

### 1.3 `agent/aa/browser/guards.py` — `eth_sendTransaction` tanpa origin/connect/scam

- `:261–287`: cabang ini **tidak** memanggil `self._guard(origin)` maupun
  `_needs_connect_gate`, padahal `personal_sign` (:124) dan typed-data (:239) memanggil.
- `:277-278` `policy.needs_gate("tx", ..., contract_ok=True)` hardcode → testnet tx di balanced
  otomatis tanpa gate (policy.py:284–290).

Rencana:
1. Panggil `v = self._guard(origin)` + `_needs_connect_gate(origin, v)` di awal cabang.
2. `contract_ok` = hasil nyata: `policy.allowlisted_contract(chain, to)` (testnet + kontrak
   allowlist = auto; selain itu gate).
3. `_log(kind="tx", origin=origin)` supaya ada jejak per origin.

Uji negatif wajib:
- origin drainer (`scam_check=bad`) + `eth_sendTransaction` → `Denied`.
- tx testnet ke kontrak **tidak** di allowlist → `Gate` (bukan auto).
- tx testnet ke kontrak allowlist → auto (jalan seperti sekarang) + `_log` mencatat origin.

### 1.4 `agent/aa/policy.py` — `needs_gate` & gate `mati`

- `:264-265` `if sc == "mati": return False, []` dievaluasi sebelum cabang mainnet, padahal
  docstring `:251-258` menyatakan "mainnet SELALU gate, tanpa jalur bypass".
- `AA_GATE_OFF_ENABLE` dibaca dari env proses pemanggil (tanpa jejak).

Rencana:
1. Pindahkan evaluasi mainnet/deploy-mainnet/risky-permit **sebelum** `sc == "mati"`.
   `mati` hanya menghapus gate untuk aksi **non-mainnet**.
2. `AA_GATE_OFF_ENABLE` tetap syarat, tapi setiap kali `mati` dipakai untuk aksi yang butuh gate
   → tulis event `gate_scope` ke DB (jejak audit) dan kirim notice sekali per hari.
3. Perbarui docstring `agent/aa/policy.py` supaya cocok dengan perilaku.

Uji negatif wajib:
- `AA_GATE_SCOPE=mati` + `tx mainnet` → **tetap** `True`.
- `AA_GATE_SCOPE=mati` + `tx testnet` → `False`.
- `AA_GATE_SCOPE=mati` tanpa `AA_GATE_OFF_ENABLE=1` → tetap gate (mati tidak aktif).

---

## 2. Grup 2 — kit: instalasi (P0 #5–#11)

### 2.1 `setup.sh` + `.env.example` — rahasia default
`.env.example:2-3` `APP_PIN=123456`, `CRON_TOKEN=change-me-...`; `setup.sh:70` menyalin apa
adanya; `--check` tidak menolak.
- Setup **membuat** `APP_PIN` (6 digit) dan `CRON_TOKEN` (`openssl rand -hex 32`) saat menyalin.
- `--check` **gagal** bila nilainya masih contoh, atau permission `.env.local`/`data/airdrop.db`
  bukan `600`.
- `chmod 600` `.env.local`, `data/airdrop.db`, `data/aa-home/.env` (dan `data/` 700).

### 2.2 `scripts/hat-exec.py:526` — `AA_WALLET_MODE` dipaksa `wm`
Setup menulis `AA_WALLET_MODE=internal`, tapi hat-exec `env.setdefault(..., "wm")` dan env proses
menang → jalur wallet kit fail-closed.
- Baca nilai dari `AA_HOME/.env` (`AA_WALLET_MODE` / `AIRDROP_HOME`), hormati `os.environ` bila
  sudah diisi; **jangan** set default `wm`. Bila kosong di keduanya → `internal` (kit tanpa
  wrapper).

### 2.3 `scripts/hat-validate.py:37` — quest dir home lama
`QUEST_DIR` default `HOME/.airdrop-agent/quests`, mengabaikan `HAT_AA_HOME`.
- `HAT_QUEST_DIR` → `HAT_AA_HOME/quests` → `HOME/.airdrop-agent/quests` (berurutan).
- `scripts/audit-aa-home.sh` dinaikkan: bukan grep, tapi jalankan python yang benar-benar
  me-resolve nilai efektif dan bandingkan dengan `HAT_AA_HOME` (gagal bila beda).

### 2.4 `src/lib/bot.ts` — bot menunjuk agent salah
`:54-55` `AA_BIN`/`AA_CWD` default `aa` / `./vendor/airdrop-agent`; `:62` tanpa `AIRDROP_HOME`.
`:171` spawn `./scripts/hat-exec-gated.sh` dengan `cwd: "./scripts"` → path dobel.
- Pakai `HAT_AA_BIN` / `HAT_AA_CWD`, set `AIRDROP_HOME=HAT_AA_HOME` di env child.
- `triggerHatExec()`: `path.join(repoRoot, "scripts", "hat-exec-gated.sh")`, `cwd: repoRoot`.
- Bila env kosong: balas pesan jujur ("agent belum dikonfigurasi"), bukan spawn yang gagal
  diam-diam.

### 2.5 `src/lib/tgUser.ts` + setup — sesi userbot plaintext
`:17,37` sesi Telethon disimpan di tabel `settings` (`tg_user_session`) apa adanya.
- Pindah ke `data/tg-session.enc` (0600) terenkripsi AES-256-GCM dengan kunci turunan
  `sha256(CRON_TOKEN)` (tidak ada secret baru yang harus disimpan).
- Migrasi: bila baris lama ada → pindahkan lalu hapus barisnya.
- Setup/`--check`: `chmod 600` file itu (dan DB), `data/` 700.

### 2.6 `agent/templates/systemd/airdrop-agent.service:9`
`Environment=AIRDROP_HOME=__HOME__/.airdrop-agent` → `data/aa-home`.
- Placeholder `__AA_HOME__`, diisi `install.sh --service` (atau dokumentasi manual di README).

### 2.7 `agent/config/autopilot.yaml:2`
`enabled: true` + semua modul aktif → kit bisa jalan sendiri tanpa operator memilih.
- `enabled: false`; modul tetap seperti sekarang (dokumentasi cara menyalakan di README §5 +
  PANDUAN §14). Tracker standby, autopilot pun standby.

---

## 3. Urutan eksekusi & gerbang

1. Grup 1 (agent) → uji negatif 1.1–1.4 → `HAT_LESSON=0 python3 scripts/test-exec-suite.py`
   (44/44).
2. Grup 2 (kit) → `./setup.sh` di salinan bersih → `--check` (termasuk penolakan secret
   default) → `aa doctor` → suite 44/44.
3. Audit balik: `git grep` pola rahasia (scan identitas/token/path) + cek dokumen (link, angka,
   env) → CI manual di GitHub.
4. Baru push (satu commit bersih, force ke `main`).

Gerbang berhenti: suite merah, uji negatif tidak menolak, atau `--check` menerima secret
default → **tidak** di-push.

## 4. Definition of done

- 44/44 suite hijau di salinan bersih hasil `./setup.sh`.
- 3 uji negatif P0 #1–#4 lulus (menolak/menggate sesuai rencana).
- `./setup.sh --check` merah kalau `APP_PIN`/`CRON_TOKEN` masih contoh.
- Install dari clone publik: `aa_status` balanced/internal, wallet jalan tanpa `wm`.
- Scan personal: nol hit; dokumen konsisten (tanpa angka host).
- CI GitHub hijau pada commit yang dipublikasikan.

## 5. Sengaja TIDAK dikerjakan sekarang (backlog)

P1 yang sudah **terverifikasi** (12): TTL/limit gate, `vault._path` traversal, `aa/mode`
UPDATE tanpa INSERT, `scripts/hat-poll.sh` port 3112 + token di argv, `src/lib/workspace.ts`
`templates/_template` hilang, `.gitignore` belum menutup `.env`/`*.key`/`*.pem`, `install.sh
--full` no-op, `foreign_keys` mati, `latest_proof` fallback global, `proof_qa` fail-open,
`eth_abi` tak dideklarasikan, `check_page`/`_http_ok` SSRF.
Sisanya (26 item P1 + seluruh P2) belum diverifikasi — masuk backlog dengan status "belum
diverifikasi", bukan "benar".

## 6. Risiko

- Perubahan gate (#1.3, #1.4) membuat beberapa alur yang dulu otomatis kini berhenti di gate —
  itu **niat**, tapi perlu dicatat di README/PANDUAN sebagai perubahan perilaku.
- Cap token default konservatif bisa memblokir approve besar (mis. DEX router). Dokumentasikan
  cara menaikkan per chain.
- Migrasi sesi userbot (#2.5) menghapus baris lama: bila gagal di tengah, sesi harus login ulang.

---

## 7. HASIL EKSEKUSI (16 Des 2026)

| Item | Perubahan | Bukti |
|---|---|---|
| 1.1 | `agent/aa/wallet/send.py`: `_precheck()` — approve max uint256 ditolak (`AA_ALLOW_UNLIMITED_APPROVAL=1` = bypass + event `approval`); `setApprovalForAll(true)` wajib `AA_ALLOW_OPERATOR_APPROVAL=1` + gate; `policy.check_token_amount()` baru (`max_tx_token`/`max_daily_token`, default 1/10 unit) dipanggil sebelum RPC | uji negatif 1.1 (3 kasus) lulus |
| 1.2 | `gates.with_data()`: calldata UTUH + `data_len`/`data_sha256`; `[:4000]` dihapus dari payload EVM & Solana | dua payload beda ekor → `_hash` beda |
| 1.3 | `guards.py` `eth_sendTransaction`: `_guard(origin)` + `_needs_connect_gate` + `contract_ok` nyata + `_log(kind="tx")` | uji negatif 1.3 (drainer / gate / allowlist) lulus |
| 1.4 | `policy.needs_gate`: mainnet dievaluasi sebelum scope `mati`; `_note_gate_off()` tulis event `gate_scope` + notice 1×/hari; docstring disesuaikan | uji negatif 1.4 lulus |
| 2.1 | `setup.sh` mengacak `APP_PIN`/`CRON_TOKEN` saat menyalin `.env.example`; `--check` menolak nilai contoh + permission ≠600 (`.env.local`, `data/airdrop.db`, `data/aa-home/.env`, `data/`=700) | `--check` SIAP; dipaksa contoh+644 → 3 baris `✗` + BELUM SIAP |
| 2.2 | `hat-exec.py` baca `AA_WALLET_MODE` dari env → `AA_HOME/.env` → default `internal` | stub aa: `internal` dari file; `AA_WALLET_MODE=wm` di env menang |
| 2.3 | `hat-validate.py` `_quest_dir()` + flag `--quest-dir`; `audit-aa-home.sh` uji perilaku (bukan grep) + larangan `setdefault("AA_WALLET_MODE")` | `audit-aa-home.sh` → `aa-home OK` |
| 2.4 | `bot.ts`: `HAT_AA_BIN`/`HAT_AA_CWD`/`HAT_AA_HOME`, env child `AIRDROP_HOME`, pesan jujur kalau kosong; `triggerHatExec()` path absolut + cwd repo | `tsc -p tsconfig.json --noEmit` = 0 error |
| 2.5 | `tgUser.ts`: sesi di `data/tg-session.enc` (AES-256-GCM, kunci sha256(CRON_TOKEN), 0600) + migrasi baris lama; `.gitignore` menutup file itu | roundtrip nyata: file 44 B mode 600, decrypt cocok, plaintext tidak ada |
| 2.6 | template systemd/launchd `__AA_HOME__`; `install.sh` mengisi dari `AIRDROP_HOME` | sed probe: `Environment=AIRDROP_HOME=/opt/aa-home-probe` |
| 2.7 | `agent/config/autopilot.yaml`: `enabled: false`; README §4.2/§9 + PANDUAN §9.3/§14 diperbarui | `aa doctor` 27/27 OK |

Verifikasi: `agent/tests/test-p0-gate.py` 9/9 · `test-exec-suite.py` 44/44 (klon kerja DAN salinan
bersih hasil `setup.sh`) · `./setup.sh` rc=0 · `./setup.sh --check` SIAP · `tsc --noEmit` 0 error ·
`bash -n` 3 skrip OK. Belum di-push (menunggu ACC operator).

**Status 16 Des:** push kit + porting #1/#4 ke instance hidup **TERTUNDA** atas perintah operator;
lanjutan arah kerja ada di `RANCANGAN-budget-fleksibel-20261216.md`.
