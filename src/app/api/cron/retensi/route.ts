import { NextResponse } from "next/server";
import db from "@/lib/db";
import { RETENSI_HARI, retensiCutoffIso } from "@/lib/retensi";

// retensi lintas tabel (K4 + P1-17). Dipanggil cron harian via Bearer.
// Satu tempat, satu kebijakan: pesan 7 hari, event operasional 14-30 hari.
//
// F0-B (30 Nov): cutoff TIDAK boleh dibandingkan sebagai string mentah.
// Kolom menyimpan 3 format berbeda dan 'T' (0x54) > ' ' (0x20). Untuk baris
// berformat space, pembandingan string mentah membandingkan 'YYYY-MM-DD' dulu
// (benar) lalu karakter ke-11: 'T' vs ' ', sehingga SELURUH hari cutoff
// diputuskan seragam — baris yang 11 jam LEBIH MUDA dari cutoff ikut terhapus
// (jendela salah ±24 jam di sekitar cutoff). Setiap kolom dinormalisasi ke
// ISO-UTC sebelum dibandingkan. Dibuktikan dengan kontrol negatif di
// scripts/test_f0_gate.py (B).
const KEEP_DAYS = {
  messages: RETENSI_HARI, // K4 — whitelist chat (satu sumber: lib/retensi.ts)
  exec_events: 14,        // jejak executor
  cron_events: 30,        // tab Cron di detail (render 30 baris)
  alerts: 30,
  daily_quest_sets: 30,
} as const;

const iso = (days: number) => new Date(Date.now() - days * 86_400_000).toISOString();

// Normalisasi nilai kolom waktu ke ISO-8601 UTC. Menerima:
//   '2026-11-30T10:11:55.123Z'      (ISO)
//   '2026-11-30T10:11:55.123+00:00' (ISO + offset)
//   '2026-11-30 10:11:55'           (SQLite datetime('now') — UTC tanpa zona)
//   '2026-11-30 10:11:55+00:00'     (Python isoformat)
// NULL / kosong / tak terbaca → NULL (baris dipertahankan, bukan dihapus).
const SQL_ISO = (col: string) => `
  CASE
    WHEN ${col} IS NULL OR TRIM(${col}) = '' THEN NULL
    WHEN INSTR(${col}, 'T') > 0 THEN
      strftime('%Y-%m-%dT%H:%M:%fZ', replace(substr(${col}, 1, 19), ' ', 'T'))
    ELSE
      strftime('%Y-%m-%dT%H:%M:%fZ', substr(${col}, 1, 19))
  END`;

/** Hapus baris yang lebih tua dari `days`, dengan normalisasi format dulu. */
function prune(table: string, col: string, days: number): number {
  return db
    .prepare(`DELETE FROM ${table} WHERE ${SQL_ISO(col)} < ?`)
    .run(iso(days)).changes as number;
}

export async function POST() {
  const cutoff = retensiCutoffIso();
  const removed: Record<string, number> = {};

  // messages.date = ISO 'T' murni → perbandingan string sudah sahih.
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
