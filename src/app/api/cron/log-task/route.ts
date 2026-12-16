import { NextResponse } from "next/server";
import db from "@/lib/db";
import { todayWIB, parseDay } from "@/lib/day";

// Fase A auto-done (RANCANGAN-auto-done.md): hook cron/runner → centang task harian.
// Bearer cron (proxy /api/cron/*). Buktinya di pemanggil (runner); API cuma jalur tulis
// idempoten. Nol over-claim: project/task nggak ketemu = 404 jujur, bukan ok palsu.
export async function POST(req: Request) {
  const { project, task_keyword, keyword, day } = (await req.json().catch(() => ({}))) as {
    project?: string; task_keyword?: string; keyword?: string; day?: string;
  };
  const kw = (task_keyword ?? keyword ?? "").trim().toLowerCase();
  if (!project?.trim() || !kw) {
    return NextResponse.json({ error: "project + task_keyword wajib" }, { status: 400 });
  }
  // Runner mengirim slug workspace ("titan-exchange") atau nama ("Titan Exchange");
  // dulu cuma name yang dicocokkan → 404 senyap untuk semua slug.
  const key = project.trim();
  const p = db.prepare(
    "SELECT id FROM projects WHERE lower(name)=lower(?) OR lower(name)=lower(?) OR lower(workspace)=lower(?) OR lower(workspace) LIKE lower(?)"
  ).get(key, key.replace(/-/g, " "), key, `%/${key}`) as { id: number } | undefined;
  if (!p) return NextResponse.json({ error: `project '${project}' nggak ada` }, { status: 404 });

  // hari = WIB (tracker TZ Asia/Jakarta) — runner lain TZ bebas, kirim day eksplisit kalau mau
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
