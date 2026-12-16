// Satu sumber kebijakan retensi (K4). Dipakai dua pihak:
//   - src/lib/tgUser.ts      → menolak MENULIS baris di luar window (F0-A)
//   - api/cron/retensi       → memangkas baris di luar window
// Kalau dua angka ini berbeda, retensi tidak akan pernah konvergen.
export const RETENSI_HARI = 7;
export const RETENSI_MS = RETENSI_HARI * 86_400_000;

/** Batas bawah window retensi, ISO-8601 UTC ('T' + 'Z') — format messages.date. */
export const retensiCutoffIso = (now = Date.now()): string =>
  new Date(now - RETENSI_MS).toISOString();
