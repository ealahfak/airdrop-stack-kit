import { NextResponse } from "next/server";
import db from "@/lib/db";
import Database from "better-sqlite3";
import { todayWIB, wibDaySql } from "@/lib/day";
import fs from "fs";
import path from "path";
import { AA_HOME, AA_STATE_DB } from "@/lib/aaHome";

// F5b-preview — agent "what is it working on" status for the Agent tab.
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
  // REAL BUG (found 2 Dec while testing H2): hat-exec writes exec_lock as UNIX
  // SECONDS (`str(int(time.time()))`), but this line compares it with Date.now()
  // (MILLISECONDS) → the ~1.7e12 difference is always > 15 minutes, so `busy` is NEVER true.
  // Effect: the "working" state could never appear, and the whole work UI (scanline, icons
  // spinning, pulse badge, "working on it" strip) was dead from the start. Normalise
  // to seconds; tolerant if some future writer uses milliseconds.
  const lockSec = lock > 1e12 ? Math.floor(lock / 1000) : lock;
  const nowSec = Math.floor(Date.now() / 1000);
  const now = Date.now();
  const busy = lockSec > 0 && nowSec - lockSec < 15 * 60; // lock <15m = exec is running

  // Two lanes (13 Dec): 'daily' = recurring routine (no quota), 'card' = new cards
  // (capped by exec_daily_max). Display order: new cards first, daily below.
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

  // aa approval gate (P0-2) — reads the aa DB read-only. The code NEVER reaches the web:
  // aa only sends the code via a Telegram notification. Here: summary + age only.
  type Gate = { id: number; kind: string; summary: string | null; created_at: string; age_min: number };
  let gates: Gate[] = [];
  try {
    const aaDb = new Database(
      AA_STATE_DB,
      { readonly: true, fileMustExist: true },
    );
    try {
      // An expired gate (TTL 720m) must not show as "needs approval" —
      // the UI would tell the operator to type a dead code.
      gates = (aaDb.prepare("SELECT id, kind, summary, created_at FROM gates WHERE status='pending' ORDER BY id").all() as Gate[])
        .map((g) => ({ ...g, age_min: Math.round((Date.now() - Date.parse(g.created_at)) / 60000) }))
        .filter((g) => g.age_min < 720);
    } finally { aaDb.close(); }
  } catch { /* aa not installed yet / DB busy */ }

  // exec_events when the table exists (created by F5b), otherwise empty
  let events: Ev[] = [];
  try {
    events = db.prepare(
      "SELECT id, at, kind, card, detail FROM exec_events ORDER BY id DESC LIMIT 30",
    ).all() as Ev[];
  } catch { /* table does not exist yet — F5b */ }

  // H2: "what is it working on" — derived from exec_events, not a new table.
  // the last start not yet closed by done/fail/park/gate/kill = the card in flight.
  // Times MUST be compared as NUMBERS (Date.parse), not strings: the `at` format
  // has an offset (+00:00) while toISOString() is Z, so a string comparison
  // can be wrong within the same day. And future events MUST be ignored — without that
  // on replay, a `done` from the future closes the run still in flight.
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
        // F4: the last step from exec_steps (written by the hat-exec tailer). If the table
        // does not exist / the run has not started, leave null — the UI falls back to a generic label.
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
        } catch { /* table does not exist yet */ }
      }
    }
  }

  // last proof file (aa screenshot) for the "currently looking at" panel
  let proofShot: string | null = null;
  try {
    const proofs = fs.readdirSync(path.join(AA_HOME, "proofs"))
      .filter((f) => f.endsWith(".png")).sort();
    if (proofs.length) proofShot = `/api/exec/proof/${encodeURIComponent(proofs[proofs.length - 1])}`;
  } catch { /* proofs dir does not exist yet */ }

  const failStreak = Number(s("exec_fail_streak") ?? 0);
  return NextResponse.json({
    ok: true,
    state: !enabled ? "off" : busy ? "working" : failStreak >= 3 ? "parked" : "idle",
    identity, daily_max: dailyMax, done_today: doneToday.length,
    lock, fail_streak: failStreak, server_time: new Date().toISOString(), enabled,
    queue, results_today: doneToday, events, proof_shot: proofShot, gates, current,
  });
}
