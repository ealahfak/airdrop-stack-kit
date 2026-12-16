# SECURITY — Airdrop Stack Kit

Kit ini **menjalankan browser dan menandatangani transaksi** dari wallet yang Anda buat/
impor sendiri. Perlakuan yang benar: ini alat operator, bukan aplikasi konsumen.

## Aturan wajib

1. **Mulai dari testnet.** Mainnet terkunci (`allow_mainnet: false`). Membukanya adalah
   keputusan sadar operator, bukan default.
2. **Wallet terpisah.** Jangan pakai seed/akun utama. Buat wallet baru untuk kit ini.
3. **Ganti PIN tracker.** `setup.sh` membuat PIN acak; PIN itu **wajib diganti manual**
   (`APP_PIN` di `.env.local`) sebelum tracker dipakai atau dibuka dari luar host.
   Selama PIN masih PIN buatan setup, `./setup.sh --check` menampilkan peringatan.
4. **Jangan ekspos port mentah.** UI/API hanya untuk localhost atau di balik reverse proxy
   ber-TLS. `/api/cron/*` dan `/api/exec/*` memakai Bearer/cookie, `/api/health` sengaja publik.
5. **Jaga file rahasia.** `.env.local`, `data/aa-home/.env`, `data/*.db`, `data/tg-session.enc`
   harus `600`; `data/` `700`. Kit tidak pernah butuh `.env`/`.key`/`.pem` di git.
6. **Anggaran.** `max_tx_native`, `max_tx_token`, `max_daily_*`, dan kill switch adalah rem
   darurat. Jangan dinaikkan tanpa alasan, dan jangan isi wallet ini dengan dana besar.

## Melaporkan celah

- **Jangan** membuka issue publik yang memuat exploit/PoC yang bisa langsung dipakai.
- Gunakan **GitHub Security Advisory** (tab *Security* → *Report a vulnerability*) pada repo
  ini, atau hubungi pemilik repo secara privat.
- Sertakan: versi/commit, langkah reproduksi, dampak, dan apakah butuh akses lokal.
- Kami akan konfirmasi penerimaan, lalu memberi tahu saat perbaikan dirilis.

## Ruang lingkup

Berlaku untuk kode di repo ini (tracker Next.js + agent `aa`). **Di luar lingkup:** situs
pihak ketiga yang dijalankan template (bug di sana bukan bug kit ini), konfigurasi host Anda,
dan penyalahgunaan terhadap akun orang lain.

## Batas tanggung jawab

Perangkat lunak ini disediakan apa adanya (lihat `LICENSE`), tanpa jaminan. Anda yang memilih
target, wallet, dan nominal. Kehilangan dana akibat target jahat, label salah, atau PIN bocor
adalah risiko operator — kit hanya menyediakan pagar (`scam_check`, gate ACC, cap, kill switch).

## Status

`v0.1.0-beta` — dipakai operator berpengalaman. Backlog P1/P2 yang diketahui ada di
`docs/internal/RANCANGAN-P0-AUDIT-20261216.md` §5 dan `docs/internal/RANCANGAN-P1-20261216.md`.
