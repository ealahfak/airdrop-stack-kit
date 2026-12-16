# Example quests

20 template YAML, disalin dari paket `aa` — contoh **format** dan contoh alur per situs.
Tidak ada identitas, wallet, email, atau handle di dalamnya: semua nilai pribadi masuk lewat
placeholder (`{{wallet}}`, `{{email}}`, `{{url}}`) yang diisi saat run.

Semua lolos `aa quest validate` (schema + policy) saat paket ini disusun. Yang tidak bisa
dijamin: **halaman situs berubah**. Sebelum dipakai:

```bash
aa quest import config/quests/dow-points.yaml
aa quest probe https://app.dowprotocol.com/points --identity <id>   # baca halaman dulu
aa quest validate dow-points
aa quest run dow-points --identity <id> --dry
```

Sebagian besar berhenti di langkah `manual` dengan sengaja (jawab kuis, tanda tangan,
jumlah deposit, URL post X). Itu batas jujur antara otomatisasi dan keputusan operator.
Kalau elemen di halaman sudah berubah, perbaiki selectornya — atau buat ulang dengan
`aa quest new <id> <url> --gen`.

| file | alur | berhenti di |
|---|---|---|
| dow-points | connect + quiz | jawaban kuis |
| ammora-checkin | connect + daily | verifikasi X / check-in |
| vapi-earn | earn wall | sign-in |
| qyro-manifest | connect + manifest | tugas manifest |
| syqora-register | form + create | konfirmasi email |
| bullshot-gem | connect + mining | mulai mining |
| dogeos-heist | tutorial | tugas heist |
| kiedex-login | form + sign-in | Turnstile / kode |
| nilly-faucet | connect + faucet | tab faucet |
| stabilizer-faucet | faucet | claim + swap |
| flint-perps | connect + perps | buka/tutup posisi |
| whisk-swap | connect + amount | konfirmasi swap |
| polyester-trade | connect + trade | pasang trade |
| tzer0-mission | halaman berat | jalankan misi |
| folester-play | connect + play | main satu ronde |
| oripa-raffle | email entry | submit |
| codekitty-whitelist | terminal boot | intro + mint |
| zkunnamed-apply | apply form | isi + kirim |
| galxe-daily | galxe quest | verifikasi |
| discord-role | discord role | login + grind manual |
