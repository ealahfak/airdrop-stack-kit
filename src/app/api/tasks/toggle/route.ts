import { NextResponse } from "next/server";
import db from "@/lib/db";
import { todayWIB, taskDone } from "@/lib/day";

// Toggle task harian: selesai hari ini (WIB date) ↔ batal. once = selesai permanen.
export async function POST(req: Request) {
  const { id } = (await req.json().catch(() => ({}))) as { id?: number };
  if (!id) return NextResponse.json({ error: "id wajib" }, { status: 400 });
  const t = db.prepare("SELECT id, freq, last_done_date FROM tasks WHERE id=?").get(id) as
    | { id: number; freq: string; last_done_date: string | null }
    | undefined;
  if (!t) return NextResponse.json({ error: "task nggak ada" }, { status: 404 });
  const today = todayWIB();
  // siklus: daily → hari ini; weekly → sejak Senin; once → permanen (tak bisa dibatalkan)
  const next = t.freq !== "once" && taskDone(t.freq, t.last_done_date, today) ? null : today;
  db.prepare("UPDATE tasks SET last_done_date=? WHERE id=?").run(next, id);
  // sinkronkan task_logs (B1): centang manual = log auto=0, batal = buang log itu.
  // GUARD: hanya sentuh log auto=0 — log auto=1 (cron/runner) jangan dihapus oleh
  // tombol manual, supaya heatmap/streak otomasi tidak hilang.
  if (next !== null) {
    db.prepare("INSERT OR IGNORE INTO task_logs (task_id, day, auto) VALUES (?,?,0)").run(id, today);
  } else {
    db.prepare("DELETE FROM task_logs WHERE task_id=? AND day=? AND auto=0").run(id, today);
  }
  return NextResponse.json({ ok: true, done_today: t.freq === "once" ? Boolean(next ?? t.last_done_date) : taskDone(t.freq, next, today), once_done: t.freq === "once" ? Boolean(next ?? t.last_done_date) : undefined });
}
