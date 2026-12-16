import { NextResponse } from "next/server";
import db from "@/lib/db";
import { RETENSI_HARI, retensiCutoffIso } from "@/lib/retensi";

// cross-table retention (K4 + P1-17). Called by the daily cron via Bearer.
// One place, one policy: messages 7 days, operational events 14-30 days.
//
// F0-B (30 Nov): the cutoff must NOT be compared as a raw string.
// The columns hold 3 different formats and 'T' (0x54) > ' ' (0x20). For rows
// with the space format, a raw string comparison checks 'YYYY-MM-DD' first
// (correct) then character 11: 'T' vs ' ', so the WHOLE cutoff day
// is decided uniformly — rows 11 hours NEWER than the cutoff get deleted too
// (a ±24 hour error window around the cutoff). Every column is normalised to
// ISO-UTC before comparing. Proven with a negative control in
// scripts/test_f0_gate.py (B).
const KEEP_DAYS = {
  messages: RETENSI_HARI, // K4 — whitelist chat (satu sumber: lib/retensi.ts)
  exec_events: 14,        // the executor trail
  cron_events: 30,        // the Cron tab in detail (renders 30 rows)
  alerts: 30,
  daily_quest_sets: 30,
} as const;

const iso = (days: number) => new Date(Date.now() - days * 86_400_000).toISOString();

// Normalise a time column value to ISO-8601 UTC. Accepts:
//   '2026-11-30T10:11:55.123Z'      (ISO)
//   '2026-11-30T10:11:55.123+00:00' (ISO + offset)
//   '2026-11-30 10:11:55'           (SQLite datetime('now') — UTC with no zone)
//   '2026-11-30 10:11:55+00:00'     (Python isoformat)
// NULL / empty / unreadable → NULL (the row is kept, not deleted).
const SQL_ISO = (col: string) => `
  CASE
    WHEN ${col} IS NULL OR TRIM(${col}) = '' THEN NULL
    WHEN INSTR(${col}, 'T') > 0 THEN
      strftime('%Y-%m-%dT%H:%M:%fZ', replace(substr(${col}, 1, 19), ' ', 'T'))
    ELSE
      strftime('%Y-%m-%dT%H:%M:%fZ', substr(${col}, 1, 19))
  END`;

/** Delete rows older than `days`, normalising the format first. */
function prune(table: string, col: string, days: number): number {
  return db
    .prepare(`DELETE FROM ${table} WHERE ${SQL_ISO(col)} < ?`)
    .run(iso(days)).changes as number;
}

export async function POST() {
  const cutoff = retensiCutoffIso();
  const removed: Record<string, number> = {};

  // messages.date = pure ISO 'T' → a string comparison is already sound.
  removed.messages = db.prepare("DELETE FROM messages WHERE date < ?").run(cutoff).changes;
  removed.exec_events = prune("exec_events", "at", KEEP_DAYS.exec_events);
  removed.cron_events = prune("cron_events", "created_at", KEEP_DAYS.cron_events);
  removed.daily_quest_sets = prune("daily_quest_sets", "fetched_at", KEEP_DAYS.daily_quest_sets);
  try {
    removed.alerts = prune("alerts", "created_at", KEEP_DAYS.alerts);
  } catch {
    removed.alerts = 0; // tabel alerts opsional
  }

  const total = Object.values(removed).reduce((a, b) => a + b, 0);
  db.prepare(
    "INSERT INTO settings (key, value) VALUES ('job_ok:retensi', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value"
  ).run(new Date().toISOString());

  return NextResponse.json({ ok: true, deleted: total, by_table: removed, cutoff, keep_days: KEEP_DAYS });
}
