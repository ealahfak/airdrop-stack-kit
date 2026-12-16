# RANCANGAN — Budget fleksibel per template (16 Des 2026)

Status: **DIEKSEKUSI 16 Des 2026** — modul `aa/budget.py` + hook + 8 uji (§10). Objek:
`ealahfak/airdrop-stack-kit`, sesudah P0 (`RANCANGAN-P0-AUDIT-20261216.md` §7, commit `21a4894`).

Push kit: **SUDAH** (commit `1d624e2` di `main`, CI `gate-exec` hijau). Masih tertunda:
porting #1 + #4 + modul budget ini ke instance hidup `/root/projects/airdrop-agent`.

Tujuan: **eksekutor menyesuaikan sendiri nominal approve/transfer per kartu** — operator tidak
mengisi angka tiap kali — tanpa membuat cap jadi formalitas.

---

## 1. Realita kode (diverifikasi ke file:line, bukan asumsi)

| Fakta | Bukti |
|---|---|
| Template quest divalidasi terhadap daftar kunci tertutup; kunci tak dikenal = error | `agent/aa/quest/dsl.py:64` (`KNOWN_KEYS`), `:120` (`unknown keys`) |
| Runner memegang objek quest utuh sebelum browser dibuat | `agent/aa/quest/runner.py:682` (`run(q, ...)`), Browser di `:734` |
| Satu proses = satu quest (`aa quest run <id>`); hat-exec memanggil CLI itu | `scripts/hat-exec.py:aa_call` |
| Semua approve/transfer EVM (burner **dan** WM) lewat satu choke point | `agent/aa/wallet/send.py:77` (`_precheck`), `:98` → `policy.check_token_amount` |
| Cap token saat ini global per chain | `agent/aa/policy.py:311` `check_token_amount` (`max_tx_token`/`max_daily_token`) |
| Gate/park sudah ada dan dipakai untuk aksi berisiko | `gates.require` (raise `Gate`, exit 10) → hat-exec parkir kartu `needs_operator` |
| Solana tidak lewat cap token (hanya `check_value` native) | `guards.py` `_sol_sync` |

Konsekuensi desain: **jangan** taruh logika di hat-exec (dia cuma memanggil CLI). Taruh di `aa`
supaya `aa quest run` manual, CLI approve, dan jalur browser memakai aturan yang sama.

---

## 2. Skema template (aditif, opsional)

```yaml
id: some-defi-quest
budget:
  token: "0x..."        # opsional; kosong = semua token yang disentuh template
  approve_max: auto     # auto | <angka unit penuh>   (default: auto)
```

- Tanpa blok `budget:` → perilaku hari ini (cap chain), nol perubahan untuk semua template lama.
- `dsl.py`: `"budget"` masuk `KNOWN_KEYS` + validasi tipe (dict; kunci hanya
  `token|approve_max`; angka ≥ 0 atau string `auto`). `daily_max`/`native_max` sengaja
  TIDAK ada: kunci yang diterima tapi diabaikan = persis kelas bug yang dicegah validator.

## 3. Aturan keputusan (satu tabel, tidak ada cabang lain)

| Kondisi | Hasil |
|---|---|
| Template tanpa `budget:` | cap chain (`policy.check_token_amount`) — seperti sekarang |
| `budget.approve_max` angka | `min(angka, cap chain)` — template hanya boleh **memperketat** |
| `budget.approve_max: auto`, baseline **belum ada** | **Gate** (parkir); nominal yang diminta dicatat sebagai kandidat baseline |
| `budget.approve_max: auto`, ada baseline, `amount ≤ baseline × 1.5` | **Auto** (nol gate) |
| `budget.approve_max: auto`, `amount > baseline × 1.5` | **Gate**; kalau di-ACC, baseline diperbarui ke nominal baru |
| Melebihi cap chain (`max_tx_token`/`max_daily_token`) | **Deny** — tidak bisa dinegosiasi template |
| Unlimited approval (max uint256) | **Deny** (aturan P0 #1, tak berubah) |
| `budget.token` diisi dan tx menyentuh token lain | **Gate** (template tidak berwenang untuk token itu) |
| Aksi mainnet | **Gate** (aturan P0 #4, tak berubah) |

Prinsip: **baseline hanya lahir dari run yang sudah pernah di-ACC operator.** Halaman tidak
pernah bisa menaikkan batas sendiri.

## 4. Storage baseline

`data/template_budget.json`, mode 0600, ditulis atomik (tmp + rename):

```json
{"some-defi-quest": {"0xTOKEN": {"amount": 5.0, "decimals": 18,
                                "runs": 3, "seen_at": "2026-12-16T10:00:00Z"}}}
```

Baseline lebih tua dari `budget_ttl_days` (default 30) → dianggap tidak ada → Gate sekali lagi.
Alasan: harga/pola berubah; baseline abadi = cap yang tak pernah ditinjau.

## 5. Titik hook (perkiraan LOC)

| File | Tambahan | Isi |
|---|---|---|
| `agent/aa/budget.py` (baru) | ~110 | `activate(q)`/`clear()`, `cap_for(token)` → `(mode, value, reason)`, `observe(token, amount)`, `learn(token, amount)`, baca/tulis JSON baseline |
| `policy.check_token_amount` | ~10 | panggil `budget.effective(chain, token)` → cap = `min(chain, template)`; kembalikan alasan untuk pesan Deny/Gate |
| `send._precheck` | ~8 | kalau `budget.verdict()` = `gate` → `gates.require("budget", …)`; kalau `auto` → lanjut + `observe()` |
| `quest/runner.run` | ~4 | `budget.activate(q)` setelah `run_id` (baris ~705), `budget.clear()` di `finally` |
| `dsl.py` | ~20 | kunci + validasi |
| Docs | ~10 | README §4.2 + PANDUAN §12.1 (bentuk blok `budget`, arti `auto`) |

Total ~160 baris + uji.

## 6. Uji wajib (negatif lebih penting daripada happy path)

1. Template tanpa `budget:` → perilaku identik sekarang (cap chain), tidak ada file baseline ditulis.
2. `approve_max: auto`, baseline kosong → **Gate**, baseline **tidak** dibuat sebelum ACC.
3. Baseline 5 unit, minta 5 → **auto**; minta 8 (>1.5×) → **Gate**.
4. Baseline 5 unit tapi chain `max_tx_token` = 2 → **Deny** (chain menang).
5. `budget.token: 0xA`, tx menyentuh `0xB` → **Gate**.
6. Baseline 40 hari lalu → **Gate** lagi (TTL).
7. Dua approve berurutan dalam satu run → spend harian tetap dihitung benar.
8. Unlimited approval & mainnet tetap Deny/Gate (regresi P0 #1/#4).

Suite baru `agent/tests/test-budget.py` (assert-based, offline; `decimals()` dipatch seperti
`test-p0-gate.py`), lalu `test-exec-suite.py` wajib tetap 44/44.

## 7. Risiko & mitigasi

| Risiko | Mitigasi |
|---|---|
| Baseline pertama di-ACC untuk nominal yang salah → cap terlalu besar | faktor 1.5, TTL 30 hari, dan baseline hanya per (template, token); bukan global |
| Nominal "auto" dipakai untuk drainer | baseline hanya dari ACC; origin tetap lewat `scam_check` + connect gate (P0 #3) |
| Cap chain kecil memblokir quest sah | pesan Deny menyebut kunci `policy.yaml` yang harus dinaikkan; operator menaikkan sadar |
| Dua proses (cron + manual) menulis baseline bersamaan | tulis atomik + last-writer-wins; nilai hanya naik lewat ACC, jadi race = gate tambahan, bukan bypass |
| Template dari pihak ketiga mengklaim `approve_max: 999` | tetap `min(chain cap, angka)` → chain menang |
| Operator bingung kenapa kartu parkir | ringkasan gate menyebut: template, token, nominal diminta, baseline, alasan |

## 8. Urutan rollout (tidak boleh dibalik)

1. Kit: implementasi + 8 uji + suite 44/44 + `tsc`/`bash -n` bersih.
2. Kit: `--check` + salinan bersih tetap SIAP (budget tidak boleh mengubah instalasi).
3. Live: **#1 + #4 dulu** (tertunda, lihat header), lalu modul budget ini.
4. Live: **#2 (cap token) + #3 (origin/connect guard)** baru dinyalakan setelah budget ini ada —
   supaya quest router tidak berhenti di angka statis.

## 9. Sengaja TIDAK dibuat

- Auto-raise cap dari permintaan halaman tanpa ACC (itu menyerahkan kunci).
- Budget global lintas template (satu template nakal akan menaikkan cap semua).
- Integrasi UI tracker (tombol/panel) — cukup dikelola dari YAML + gate; UI menyusul kalau
  terbukti dipakai.
- Perubahan pada cap Solana (belum ada cap token di sana; di luar lingkup P0).

---

## 10. HASIL EKSEKUSI (16 Des 2026)

| Bagian | Realisasi |
|---|---|
| `agent/aa/budget.py` (baru) | 116 baris: `activate/clear/active`, `verdict()`, `learn()`, JSON baseline `data/template_budget.json` (0600, tmp+rename), TTL 30 hari, faktor 1.5 |
| `dsl.py` | `budget` masuk `KNOWN_KEYS`; validasi: dict, `token` harus 0x+40 hex, `approve_max` = `auto` atau angka ≥ 0, kunci lain ditolak |
| `wallet/send.py` `_precheck` | cap chain **dulu** (`check_token_amount`), lalu `budget.verdict()`: `deny` → `Denied`, `gate` → `gates.require("budget", …)` lalu `budget.learn()` hanya setelah gate di-ACC |
| `quest/runner.py` `run()` | `budget.activate(q)` sebelum browser dibuat — reset tiap quest (aman untuk `run_daily`) |

Bukti:
- `agent/tests/test-budget.py` → **8/8 PASS** (termasuk: tanpa blok = perilaku lama & nol file
  baseline; baseline baru lahir setelah ACC; 1.5× batas; TTL 40 hari → gate; `token` scope;
  `approve_max` angka menolak 3 unit; baseline file 0600; `activate` reset antar quest).
- `agent/tests/test-p0-gate.py` → **9/9 PASS** (tidak ada regresi P0).
- `dsl.validate` untuk 20 template contoh → 0 error; `budget` valid/invalid diuji lima kasus.
- `test-exec-suite.py` → 44/44 · `tsc -p tsconfig.json --noEmit` → 0 error ·
  `scripts/audit-aa-home.sh` → `aa-home OK`.

Yang TIDAK dibuat sesuai §9: `daily_max`/`native_max` (kunci diterima-tapi-diabaikan = kelas bug
yang justru dicegah validator), auto-raise dari permintaan halaman, UI tracker, dan cap Solana.
