// One source of the retention policy (K4). Used by two parties:
//   - src/lib/tgUser.ts      → refuses to WRITE rows outside the window (F0-A)
//   - api/cron/retensi       → trims rows outside the window
// If these two numbers differ, retention will never converge.
export const RETENSI_HARI = 7;
export const RETENSI_MS = RETENSI_HARI * 86_400_000;

/** Lower bound of the retention window, ISO-8601 UTC ('T' + 'Z') — the messages.date format. */
export const retensiCutoffIso = (now = Date.now()): string =>
  new Date(now - RETENSI_MS).toISOString();
