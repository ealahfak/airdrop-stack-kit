import { NextResponse } from "next/server";
import db from "@/lib/db";
import Database from "better-sqlite3";
import { todayWIB, wibDaySql } from "@/lib/day";
import fs from "fs";
import path from "path";
import { AA_HOME, AA_STATE_DB } from "@/lib/aaHome";

// F5b-preview — status agent "lagi kerja apa" untuk tab Agent.
// Sumber kebenaran: exec_events (log cron/aa) + opportunities acc/done + settings.
// Nol LLM, nol auto-exec di sini — murni pembacaan state.

type Ev = { id: number; at: string; kind: string; card: string | null; detail: string | null };

export async function GET() {
  const s = (k: string) =>
    (db.prepare("SELECT value FROM settings WHERE key=?").get(k) as { value: string } | undefined)?.value;
  const enabled = s("exec_enabled") === "1";
  const identity = s("exec_identity") ?? "executor1";
  const dailyMax = Number(s("exec_daily_max") ?? 5);
  const lock = Number(s("exec_lock") ?? 0);
  // BUG NYATA (ketemu 2 Des saat uji H2): hat-exec menulis exec_lock sebagai UNIX
  // DETIK (`str(int(time.time()))`), tapi baris ini membandingkannya dengan Date.now()
  // (MILIDETIK) → selisih ~1.7e12 selalu > 15 menit, jadi `busy` TIDAK PERNAH true.
  // Efeknya: state "working" mustahil muncul, dan seluruh UI kerja (scanline, ikon
  // berputar, badge pulse, strip "sedang mengerjakan") mati sejak awal. Normalisasi
  // ke detik; toleran kalau suatu saat ada penulis yang memakai milidetik.
  const lockSec = lock > 1e12 ? Math.floor(lock / 1000) : lock;
  const nowSec = Math.floor(Date.now() / 1000);
  const now = Date.now();
  const busy = lockSec > 0 && nowSec - lockSec < 15 * 60; // lock <15m = exec lagi jalan

  // Dua lane (13 Des): 'daily' = rutin berulang (tanpa kuota), 'card' = kartu baru
  // (dibatasi exec_daily_max). Urutan tampil: kartu baru dulu, daily di bawah.
  const queue = db.prepare(
    "SELECT id, name, tier, quest_type, updated_at, COALESCE(queue,'card') AS lane "
    + "FROM opportunities WHERE status='acc' "
    + "ORDER BY COALESCE(queue,'card')='daily', updated_at",
  ).all() as Array<Record<string, unknown>>;

  const today = todayWIB();
  const win = wibDaySql("updated_at", today);
  const doneToday = db.prepare(
    `SELECT id, name, outcome, reward, proof_json, updated_at FROM opportunities WHERE status='done' AND ${win.sql} AND json_extract(proof_json,'$.via')='exec' ORDER BY updated_at DESC`,
  ).all(...win.params) as Array<Record<string, unknown>>;

  // Gate approval aa (P0-2) — baca DB aa read-only. Kode TIDAK pernah dibawa ke web:
  // aa cuma mengirim kode lewat notif Telegram. Di sini hanya ringkasan + umur.
  type Gate = { id: number; kind: string; summary: string | null; created_at: string; age_min: number };
  let gates: Gate[] = [];
  try {
    const aaDb = new Database(
      AA_STATE_DB,
      { readonly: true, fileMustExist: true },
    );
    try {
      // Gate kedaluwarsa (TTL 720m) tidak boleh tampil sebagai "butuh approval" —
      // UI akan menyuruh operator mengetik kode yang sudah mati.
      gates = (aaDb.prepare("SELECT id, kind, summary, created_at FROM gates WHERE status='pending' ORDER BY id").all() as Gate[])
        .map((g) => ({ ...g, age_min: Math.round((Date.now() - Date.parse(g.created_at)) / 60000) }))
        .filter((g) => g.age_min < 720);
    } finally { aaDb.close(); }
  } catch { /* aa belum terpasang / DB sibuk */ }

  // exec_events kalau tabelnya sudah ada (F5b buat), kalau belum = kosong
  let events: Ev[] = [];
  try {
    events = db.prepare(
      "SELECT id, at, kind, card, detail FROM exec_events ORDER BY id DESC LIMIT 30",
    ).all() as Ev[];
  } catch { /* tabel belum ada — F5b */ }

  // H2: "sedang mengerjakan apa" — diturunkan dari exec_events, bukan tabel baru.
  // start terakhir yang belum ditutup done/fail/park/gate/kill = kartu yang jalan.
  // WAJIB bandingkan waktu sebagai ANGKA (Date.parse), bukan string: format `at`
  // ber-offset (+00:00) sementara toISOString() ber-Z, jadi perbandingan string
  // bisa salah di hari yang sama. Dan WAJIB abaikan event masa depan — tanpa itu
  // saat replay, `done` dari masa depan menutup run yang sedang berjalan.
  type Cur = { id: number | null; card: string; template: string | null; at: string; elapsed_s: number;
    run_id?: string | null; step?: string | null; step_ok?: number | null; step_at?: string | null };
  let current: Cur | null = null;
  if (busy) {
    const nowMs = Date.now();
    const started = events.find((e) => e.kind === "start" && e.card && Date.parse(e.at) <= nowMs);
    if (started) {
      const closed = events.some(
        (e) =>
          Date.parse(e.at) > Date.parse(started.at) &&
          e.card === started.card &&
          ["done", "fail", "park", "gate", "kill"].includes(e.kind),
      );
      if (!closed) {
        const row = db.prepare("SELECT id FROM opportunities WHERE name=?").get(started.card) as
          | { id: number }
          | undefined;
        const tpl = started.detail?.replace(/^template\s+/, "").split(" · ")[0] ?? null;
        current = {
          id: row?.id ?? null,
          card: started.card as string,
          template: tpl,
          at: started.at,
          elapsed_s: Math.max(0, Math.round((nowMs - Date.parse(started.at)) / 1000)),
        };
        // F4: langkah terakhir dari exec_steps (ditulis tailer hat-exec). Kalau tabel
        // belum ada / run belum mulai, biarkan null — UI jatuh ke label generik.
        try {
          const run = db.prepare(
            "SELECT id FROM exec_runs WHERE card_id=? AND datetime(started_at) >= datetime('now','-2 hours') ORDER BY started_at DESC LIMIT 1",
          ).get(row?.id ?? -1) as { id: string } | undefined;
          if (run) {
            const st = db.prepare(
              "SELECT label, ok, at FROM exec_steps WHERE run_id=? ORDER BY seq DESC LIMIT 1",
            ).get(run.id) as { label: string; ok: number | null; at: string } | undefined;
            current.run_id = run.id;
            current.step = st?.label ?? null;
            current.step_ok = st?.ok ?? null;
            current.step_at = st?.at ?? null;
          }
        } catch { /* tabel belum ada */ }
      }
    }
  }

  // proof file terakhir (screenshot aa) buat panel "lagi ngeliat"
  let proofShot: string | null = null;
  try {
    const proofs = fs.readdirSync(path.join(AA_HOME, "proofs"))
      .filter((f) => f.endsWith(".png")).sort();
    if (proofs.length) proofShot = `/api/exec/proof/${encodeURIComponent(proofs[proofs.length - 1])}`;
  } catch { /* proofs dir belum ada */ }

  const failStreak = Number(s("exec_fail_streak") ?? 0);
  return NextResponse.json({
    ok: true,
    state: !enabled ? "off" : busy ? "working" : failStreak >= 3 ? "parked" : "idle",
    identity, daily_max: dailyMax, done_today: doneToday.length,
    lock, fail_streak: failStreak, server_time: new Date().toISOString(), enabled,
    queue, results_today: doneToday, events, proof_shot: proofShot, gates, current,
  });
}
