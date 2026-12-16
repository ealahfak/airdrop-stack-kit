import { NextResponse } from "next/server";
import db from "@/lib/db";
import { todayWIB, taskDone } from "@/lib/day";

// Toggle a daily task: done today (WIB date) ↔ cancelled. once = permanently done.
export async function POST(req: Request) {
  const { id } = (await req.json().catch(() => ({}))) as { id?: number };
  if (!id) return NextResponse.json({ error: "id required" }, { status: 400 });
  const t = db.prepare("SELECT id, freq, last_done_date FROM tasks WHERE id=?").get(id) as
    | { id: number; freq: string; last_done_date: string | null }
    | undefined;
  if (!t) return NextResponse.json({ error: "task nggak ada" }, { status: 404 });
  const today = todayWIB();
  // cycle: daily → today; weekly → since Monday; once → permanent (cannot be cancelled)
  const next = t.freq !== "once" && taskDone(t.freq, t.last_done_date, today) ? null : today;
  db.prepare("UPDATE tasks SET last_done_date=? WHERE id=?").run(next, id);
  // keep task_logs in sync (B1): manual tick = log with auto=0, cancel = drop that log.
  // GUARD: touch only auto=0 logs — auto=1 logs (cron/runner) must not be deleted by
  // the manual button, so the automation heatmap/streak is not lost.
  if (next !== null) {
    db.prepare("INSERT OR IGNORE INTO task_logs (task_id, day, auto) VALUES (?,?,0)").run(id, today);
  } else {
    db.prepare("DELETE FROM task_logs WHERE task_id=? AND day=? AND auto=0").run(id, today);
  }
  return NextResponse.json({ ok: true, done_today: t.freq === "once" ? Boolean(next ?? t.last_done_date) : taskDone(t.freq, next, today), once_done: t.freq === "once" ? Boolean(next ?? t.last_done_date) : undefined });
}
