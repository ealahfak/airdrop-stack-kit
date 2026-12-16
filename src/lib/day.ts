// Satu sumber "hari ini" untuk seluruh app (P1-20).
// Operator TZ = Asia/Jakarta (WIB, UTC+7). Cron/runner lain TZ bebas → kirim `day` eksplisit.
export const WIB_OFFSET_MS = 7 * 3600_000;

/** Tanggal WIB format YYYY-MM-DD untuk sebuah instant. */
export function todayWIB(now: number = Date.now()): string {
  return new Date(now + WIB_OFFSET_MS).toISOString().slice(0, 10);
}

/** Geser tanggal (YYYY-MM-DD) sebanyak n hari; boleh negatif. */
export function shiftWIBDay(day: string, n: number): string {
  const t = Date.parse(`${day}T00:00:00Z`) + n * 86_400_000;
  return new Date(t).toISOString().slice(0, 10);
}

/** Senin (WIB) dari tanggal tertentu — dipakai freq 'weekly'. */
export function weekStartOf(day: string = todayWIB()): string {
  const dow = new Date(`${day}T00:00:00Z`).getUTCDay(); // 0 = Minggu
  return shiftWIBDay(day, -((dow + 6) % 7)); // Senin = 0
}

export type Freq = "once" | "daily" | "weekly";

/** Task dianggap selesai pada siklus berjalan? once = permanen, weekly = sejak Senin. */
export function taskDone(freq: string, lastDone: string | null, today: string = todayWIB()): boolean {
  if (!lastDone) return false;
  if (freq === "once") return true;
  if (freq === "weekly") return lastDone >= weekStartOf(today);
  return lastDone === today;
}

/** Normalisasi input `day`; balik null kalau bukan YYYY-MM-DD. */
export function parseDay(v: unknown): string | null {
  return typeof v === "string" && /^\d{4}-\d{2}-\d{2}$/.test(v) ? v : null;
}

/**
 * Batas window satu hari WIB sebagai instant UTC ISO — untuk query kolom timestamp.
 *
 * JANGAN banding prefix string: `updated_at` menyimpan UTC (`...T17:30:00Z`), jadi
 * `LIKE '2026-11-29%'` melewatkan kartu 29 Nov 00:30 WIB (28 Nov 17:30Z) dan
 * `LIKE '2026-11-28%'` justru memasukkannya ke hari yang salah. SQLite `date(x,'utc')`
 * juga tidak bisa diandalkan (tergantung TZ proses). Window + julianday menghormati
 * offset eksplisit di nilai, jadi satu-satunya jalur yang benar.
 */
export function wibDayWindow(day: string = todayWIB()): { start: string; end: string } {
  const startMs = Date.parse(`${day}T00:00:00+07:00`);
  return {
    start: new Date(startMs).toISOString(),
    end: new Date(startMs + 86_400_000).toISOString(),
  };
}

/** SQL predicate + params untuk "kolom timestamp jatuh di hari WIB ini". */
export function wibDaySql(col: string, day: string = todayWIB()): { sql: string; params: [string, string] } {
  const { start, end } = wibDayWindow(day);
  return {
    sql: `julianday(${col}) >= julianday(?) AND julianday(${col}) < julianday(?)`,
    params: [start, end],
  };
}
