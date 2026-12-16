import { NextResponse } from "next/server";
import db from "@/lib/db";

// GET /api/exec/runs?card=191 | ?run=r777-... — the last run + its steps.
// Source: exec_runs/exec_steps (written by hat-exec from aa progress.jsonl).
export async function GET(req: Request) {
  const u = new URL(req.url);
  const card = u.searchParams.get("card");
  const runId = u.searchParams.get("run");

  let run: Record<string, unknown> | undefined;
  if (runId) {
    run = db.prepare("SELECT * FROM exec_runs WHERE id=?").get(runId) as Record<string, unknown> | undefined;
  } else if (card) {
    run = db.prepare(
      "SELECT * FROM exec_runs WHERE card_id=? ORDER BY started_at DESC LIMIT 1",
    ).get(Number(card)) as Record<string, unknown> | undefined;
  } else {
    run = db.prepare("SELECT * FROM exec_runs ORDER BY started_at DESC LIMIT 1").get() as
      | Record<string, unknown> | undefined;
  }
  if (!run) return NextResponse.json({ ok: true, run: null, steps: [] });

  const steps = db.prepare(
    "SELECT seq, at, verb, label, ok, detail FROM exec_steps WHERE run_id=? ORDER BY seq",
  ).all(String(run.id)) as Array<Record<string, unknown>>;
  return NextResponse.json({ ok: true, run, steps });
}
