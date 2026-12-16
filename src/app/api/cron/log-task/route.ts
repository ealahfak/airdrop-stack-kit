import { NextResponse } from "next/server";
import db from "@/lib/db";
import { todayWIB, parseDay } from "@/lib/day";

// Phase A auto-done (RANCANGAN-auto-done.md): a cron/runner hook → ticks the daily task.
// Cron Bearer (proxy /api/cron/*). The proof lives with the caller (runner); the API is just the write path
// idempotent. No over-claim: project/task not found = an honest 404, not a fake ok.
export async function POST(req: Request) {
  const { project, task_keyword, keyword, day } = (await req.json().catch(() => ({}))) as {
    project?: string; task_keyword?: string; keyword?: string; day?: string;
  };
  const kw = (task_keyword ?? keyword ?? "").trim().toLowerCase();
  if (!project?.trim() || !kw) {
    return NextResponse.json({ error: "project + task_keyword required" }, { status: 400 });
  }
  // The runner sends the workspace slug ("titan-exchange") or the name ("Titan Exchange");
  // only the name used to be matched → a silent 404 for every slug.
  const key = project.trim();
  const p = db.prepare(
    "SELECT id FROM projects WHERE lower(name)=lower(?) OR lower(name)=lower(?) OR lower(workspace)=lower(?) OR lower(workspace) LIKE lower(?)"
  ).get(key, key.replace(/-/g, " "), key, `%/${key}`) as { id: number } | undefined;
  if (!p) return NextResponse.json({ error: `project '${project}' nggak ada` }, { status: 404 });

  // day = WIB (tracker TZ Asia/Jakarta) — other runners have a free TZ, send day explicitly if needed
  const today = todayWIB();
  const day_ = parseDay(day) ?? today;

  const tasks = db.prepare("SELECT id, title FROM tasks WHERE project_id = ? AND freq = 'daily'").all(p.id) as Array<{ id: number; title: string }>;
  const matched = tasks.filter((t) => t.title.toLowerCase().includes(kw));
  if (!matched.length) {
    return NextResponse.json({ error: `nol task daily '${project}' cocok keyword '${kw}'` }, { status: 404 });
  }
  let logged = 0;
  for (const t of matched) {
    const r = db.prepare("INSERT OR IGNORE INTO task_logs (task_id, day, auto) VALUES (?, ?, 1)").run(t.id, day_);
    logged += r.changes;
  }
  return NextResponse.json({ ok: true, logged, day: day_ });
}
