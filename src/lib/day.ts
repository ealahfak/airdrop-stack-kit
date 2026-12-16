// One source of "today" for the whole app (P1-20).
// Operator TZ = Asia/Jakarta (WIB, UTC+7). Other crons/runners have a free TZ → send `day` explicitly.
export const WIB_OFFSET_MS = 7 * 3600_000;

/** WIB date as YYYY-MM-DD for a given instant. */
export function todayWIB(now: number = Date.now()): string {
  return new Date(now + WIB_OFFSET_MS).toISOString().slice(0, 10);
}

/** Shift a date (YYYY-MM-DD) by n days; negative allowed. */
export function shiftWIBDay(day: string, n: number): string {
  const t = Date.parse(`${day}T00:00:00Z`) + n * 86_400_000;
  return new Date(t).toISOString().slice(0, 10);
}

/** Monday (WIB) of a given date — used by freq 'weekly'. */
export function weekStartOf(day: string = todayWIB()): string {
  const dow = new Date(`${day}T00:00:00Z`).getUTCDay(); // 0 = Minggu
  return shiftWIBDay(day, -((dow + 6) % 7)); // Senin = 0
}

export type Freq = "once" | "daily" | "weekly";

/** Is the task done for the current cycle? once = permanent, weekly = since Monday. */
export function taskDone(freq: string, lastDone: string | null, today: string = todayWIB()): boolean {
  if (!lastDone) return false;
  if (freq === "once") return true;
  if (freq === "weekly") return lastDone >= weekStartOf(today);
  return lastDone === today;
}

/** Normalise the `day` input; returns null when it is not YYYY-MM-DD. */
export function parseDay(v: unknown): string | null {
  return typeof v === "string" && /^\d{4}-\d{2}-\d{2}$/.test(v) ? v : null;
}

/**
 * One WIB day's window bounds as UTC ISO instants — for timestamp column queries.
 *
 * Do NOT compare string prefixes: `updated_at` stores UTC (`...T17:30:00Z`), so
 * `LIKE '2026-11-29%'` misses the 29 Nov 00:30 WIB card (28 Nov 17:30Z) and
 * `LIKE '2026-11-28%'` files it under the wrong day. SQLite `date(x,'utc')`
 * cannot be trusted either (it depends on the process TZ). Window + julianday honour
 * the explicit offset in the value, so it is the only correct path.
 */
export function wibDayWindow(day: string = todayWIB()): { start: string; end: string } {
  const startMs = Date.parse(`${day}T00:00:00+07:00`);
  return {
    start: new Date(startMs).toISOString(),
    end: new Date(startMs + 86_400_000).toISOString(),
  };
}

/** SQL predicate + params for "the timestamp column falls on this WIB day". */
export function wibDaySql(col: string, day: string = todayWIB()): { sql: string; params: [string, string] } {
  const { start, end } = wibDayWindow(day);
  return {
    sql: `julianday(${col}) >= julianday(?) AND julianday(${col}) < julianday(?)`,
    params: [start, end],
  };
}
