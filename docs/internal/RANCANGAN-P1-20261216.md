# RANCANGAN — Tindak lanjut audit ulang 16 Des (P1 dana/rahasia + kelayakan publik)

Status: **rancangan, belum dieksekusi — menunggu ACC.**
Objek: `ealahfak/airdrop-stack-kit` @ `51b3a50`. Sumber: audit eksternal "Laporan audit ulang"
16 Des (sandbox terpisah). Dokumen ini **memverifikasi ulang** setiap klaim ke kode di repo
yang sama; klaim yang salah dikoreksi, bukan diikuti.

---

## 1. Verdict klaim (diverifikasi 16 Des di `/root/.hermes/cache/scratch/stack-clone`)

| # | Klaim audit | Verdict | Bukti |
|---|---|---|---|
| 1 | Repo sudah Public; gerbangnya pengumuman, bukan akses | **TRUE** | `gh api repos/.../airdrop-stack-kit` → `private=false` |
| 2 | `./setup.sh` + `--check` + negatif `--check` lulus | **TRUE** | sebelumnya terverifikasi (rc=0, SIAP, 3 × ✗ saat dipaksa contoh) |
| 3 | Server: `/api/health` 200, tanpa login 401, cookie benar 200, salah 401 | **TRUE** | diuji ulang di salinan bersih :3199 → `200/401/200/401` |
| 4 | `test-p0-gate` 9/9, `test-budget` 8/8, 20 template, `audit-aa-home` OK, `tsc` 0 | **TRUE** | dijalankan ulang di repo ini |
| 5 | `SECURITY.md` tidak ada | **TRUE** | `ls` → tidak ada |
| 6 | Tanpa tag rilis / CHANGELOG | **TRUE** | `git tag` kosong, tidak ada `CHANGELOG.md` |
| 7 | `.gitignore` belum menutup `.env` / `*.key` / `*.pem` | **TRUE** | `.gitignore` hanya punya `.env.local` |
| 8 | `foreign_keys` mati | **TRUE** | `src/lib/db.ts:9-10` hanya `journal_mode`+`busy_timeout`; `aa/db.py` tanpa pragma |
| 9 | `latest_proof` fallback global | **TRUE** | `scripts/hat-exec.py:607-625` (`best_any` dipakai bila tak ada prefix identity) |
| 10 | `proof_qa` fail-open + kirim screenshot ke LLM eksternal | **TRUE** | `hat-exec.py:867-877` (`return None` bila vision tak ada), `provider_chain` mengirim gambar |
| 11 | SSRF `check_page` | **TRUE** | `scripts/hat-validate.py:260` + `hat-exec.py:519` — tanpa validasi skema/host; URL berasal dari kartu (link channel) |
| 12 | Token di argv `hat-poll.sh` | **TRUE** | `scripts/hat-poll.sh:5` → `curl -H "Authorization: Bearer $TOKEN"` (shell expand ⇒ terlihat di `ps`) |
| 13 | "TTL/batas percobaan gate" | **PARTIAL** | TTL **ada** (`gates._ttl`, default 720 mnt); batas percobaan kode **tidak ada** (`gates._check_code` tanpa counter) |
| 14 | Traversal `vault._path` | **PARTIAL** | `vault.py:80-81` tak sanitasi, tapi `put_secret/get_secret` lewat `config.slug()`; jalur tak aman yang hidup: `load_evm(key)` (`vault.py:178`) dengan label dari DB/CLI — butuh penulis label, bukan remote |
| 15 | Dokumen internal ikut publik (path instance hidup) | **PARTIAL** | hanya **1** file ber-`/root/projects/...` (`RANCANGAN-budget-fleksibel:7`); dua file `RANCANGAN-*.md` memang memuat riwayat audit internal |
| 16 | CI tidak menguji `setup.sh`/`agent/config`/`agent/tests`, P0/budget tak jalan, tanpa lint | **TRUE** | `.github/workflows/ci.yml:10-16`, job hanya audit + `test-exec-suite` |
| 17 | `aa doctor` menandai identity/wallet/Telegram/browser/forge "rusak" di instalasi baru | **TRUE** | `aa/cli.py:92-134` didaftarkan tanpa `optional=True`; mekanisme `pending` sudah ada (`cli.py:151-161`) tapi hanya `captcha` memakainya |
| 18 | `setup.sh` bilang :3000, README verifikasi :3112 | **TRUE** | `setup.sh:135`, `README.md:98-101`, `PANDUAN.md:19/72` |
| 19 | `npm ci` gagal `node-gyp fchown EPERM` = keterbatasan sandbox | **TIDAK DIBANTAH** | jalur yang sama di host ini `rc=0`; bukan cacat repo |
| 20 | `aa doctor` 15/25 di sandbox | **BUKAN CACAT** | di host ini 27/27; angka tergantung RPC/jaringan |

## 2. Koreksi terhadap laporan

- Klaim "dua file memuat path instance hidup" → **hanya satu**; yang benar untuk dua file adalah
  "memuat riwayat audit internal".
- Klaim "TTL gate" → TTL ada; yang hilang hanya batas percobaan kode.
- Traversal vault: dampaknya **bukan** remote — butuh label yang dikendalikan operator/DB.
  Tetap layak difix (murah), tapi bukan jalur eskalasi publik.

## 3. Rencana fix

### A. Dana & rahasia (dikerjakan lebih dulu)

| Item | Perubahan | Uji |
|---|---|---|
| A1 `.gitignore` | tambah `.env`, `.env.*` (kecuali `!.env.example`), `*.key`, `*.pem`, `*.p12`, `id_rsa*` | `git check-ignore -v .env test.key` = ter-ignore |
| A2 `hat-poll.sh` token argv | kirim header lewat stdin: `printf 'header = "Authorization: Bearer %s"\n' "$TOKEN" \| curl -K - …` | `ps` saat jalan tidak memuat token; endpoint tetap 200 |
| A3 `vault._path` | tolak `name` yang memuat `/`, `\`, `..`, string kosong → `Denied`; label tetap boleh huruf/angka/`-_.` | uji: `load_evm("../../x")` → Denied; label normal tetap jalan |
| A4 `foreign_keys` | `src/lib/db.ts` + `aa/db.py`: `PRAGMA foreign_keys=ON` saat koneksi | `PRAGMA foreign_keys` = 1; suite 44/44 + pytest live-style tidak regresi |
| A5 `latest_proof` | bila `identity` diberikan dan tak ada PNG ber-prefix identity → **None** (jangan fallback), alasan masuk feedback | uji: PNG milik identity lain tidak dipakai sebagai bukti |
| A6 `proof_qa` (privasi + fail-open) | (a) alasan `None` selalu dikembalikan ke kartu (tidak senyap), (b) gate consent `HAT_VISION_EXTERNAL=1` untuk mengirim gambar ke provider; default **0** = tidak kirim, verdict "vision eksternal off" | uji: env kosong → tidak ada panggilan jaringan, alasan terlihat |
| A7 `check_page` / `_http_ok` | hanya `http/https`, tolak host loopback/privat/link-local & `file:`/`gopher:`; redirect diperiksa ulang | uji: `http://127.0.0.1`, `http://169.254.169.254`, `file:///etc/passwd` → ditolak sebelum request |

### B. Kelayakan rilis publik
- `SECURITY.md`: cara lapor, larangan mainnet/dana besar, batas tanggung jawab.
- Pindahkan `RANCANGAN-*.md` → `docs/internal/` + catatan "dokumen historis internal".
- Peringatan risiko di **atas** README (bukan hanya §9).
- `CHANGELOG.md` + tag `v0.1.0-beta` (setelah A+B mendarat).

### C. CI
- Job cepat (jalan di setiap PR): `tsc --noEmit`, `agent/tests/test-p0-gate.py`,
  `agent/tests/test-budget.py`, negatif `setup.sh --check`.
- `paths:` tambah `setup.sh`, `agent/config/**`, `agent/tests/**`, `SECURITY.md`.

### D. Kosmetik
- `doctor`: tandai identity/wallets/telegram_*/browser/forge/x/discord/email/solana sebagai
  `optional=True` (kategori "belum aktif"), sisakan fail-hard: `home_0700`, `env_0600`,
  `vault_password`, `kill`, `policy`, `rpc_*`.
- Samakan port di `setup.sh`/`PANDUAN` dengan README (3000 default, 3112 contoh eksplisit).

## 4. Gerbang uji

`test-p0-gate` 9/9 · `test-budget` 8/8 · `test-exec-suite` 44/44 · `setup.sh` rc=0 ·
`--check` SIAP + negatifnya tetap merah · `tsc` 0 · `bash -n` skrip yang disentuh ·
`aa doctor` di instalasi baru = "belum aktif", bukan "rusak" · scan rahasia tracked+history 0.

## 5. Risiko

- A4 (foreign_keys ON) bisa memunculkan pelanggaran FK laten pada DB lama → jalankan
  `PRAGMA foreign_key_check` dulu; kalau ada baris yatim, bersihkan **sebelum** mengaktifkan.
- A5 mengubah jalur bukti: kartu yang selama ini "menumpang" screenshot identity lain akan
  gagal → niat, tapi bisa menaikkan parkir sampai template menamai screenshot per identity.
- A6 default off mengurangi kualitas QA otomatis sampai operator menyalakan consent.
- A7 bisa memblokir kartu yang memakai URL lokal (dev) — dokumentasikan override
  `HAT_ALLOW_PRIVATE_URL=1` untuk pengujian sendiri.

## 6. Sengaja di luar lingkup

P2 sisa, `npm audit` + Dependabot (butuh registry/CI), badge CI, CONTRIBUTING/template issue,
dan pemisahan kategori `aa doctor` yang lebih dalam dari penandaan `optional`.

---

## 7. HASIL EKSEKUSI (16 Des 2026) — A + B + C

| Item | Realisasi | Bukti |
|---|---|---|
| A1 | `.gitignore`: `.env`, `.env.*` (+`!.env.example`), `*.key`, `*.pem`, `*.p12`, `id_rsa*` | `git check-ignore` lolos untuk 4 nama (uji P1) |
| A2 | `hat-poll.sh` kirim token lewat stdin `curl -K -` | `ps` tidak memuat token (argv hanya URL) |
| A3 | `vault._path` menolak `/`, `\`, `..`, kosong; `kind` ikut dicek | uji P1: 5 nama ditolak, label normal lolos |
| A4 | `foreign_keys=ON` di `src/lib/db.ts`; pragma di `aa/db.py` (no-op) | `pragma foreign_keys=1`, `foreign_key_check=[]` |
| A5 | `latest_proof(identity)` tanpa fallback global | uji P1: PNG identity lain → `None` |
| A6 | `proof_qa` opt-in `HAT_VISION_EXTERNAL=1`; alasan tercatat `proof.proof_qa` | uji P1: tanpa env → `(None, "vision eksternal off…")` |
| A7 | `hat_common.url_public()`; dipakai `check_page` + `_http_ok` | uji P1: 127.0.0.1 / 169.254.169.254 / file:// / localhost ditolak; IP publik lolos |
| B | `SECURITY.md`, `CHANGELOG.md`, `docs/internal/` (3 RANCANGAN + README), peringatan risiko di atas README, PIN wajib diganti | berkas ada; `--check` memperingatkan selama PIN masih PIN setup (hash `APP_PIN_AUTO_SHA`) |
| C | job CI `fast`: tsc + test-p0 + test-budget + test-p1 + `bash -n` + gate rahasia default (harus MERAH); `paths:` diperluas | workflow YAML valid, langkah dijalankan lokal satu per satu |

Perubahan fixture yang diperlukan: `test-exec-suite.py` menamai PNG `stub.png` (tanpa prefix
identity) — perilaku lama yang kini ditolak A5. Fixture diubah meniru engine
(`<identity>_stub.png`) dan cek memakai akhiran; suite kembali 44/44.

Uji: `test-p0-gate` 9/9 · `test-budget` 8/8 · `test-p1` 5/5 (venv python 3.12 + requirements,
meniru CI) · `test-exec-suite` 44/44 · `tsc` 0 · `--check` negatif tetap merah.
