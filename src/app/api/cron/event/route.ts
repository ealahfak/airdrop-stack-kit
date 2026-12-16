import { NextResponse } from "next/server";
import db from "@/lib/db";
import { todayWIB } from "@/lib/day";

// Log status cron per project (Bearer) — dipanggil runner/hat-exec.
// ok = silent (counter only), fail = a notice appears on the card (red) until the next success.
export async function POST(req: Request) {
  const { project, cron_name, status, detail } = (await req.json().catch(() => ({}))) as {
    project?: string; cron_name?: string; status?: string; detail?: string;
  };
  if (!project?.trim() || !cron_name?.trim() || !["ok", "fail"].includes(status ?? "")) {
    return NextResponse.json({ error: "project + cron_name + status(ok|fail) required" }, { status: 400 });
  }
  // The runner sends the workspace slug ("titan-exchange") or the name ("Titan Exchange");
  // only the name used to be matched → a silent 404 for every slug.
  const key = project.trim();
  const p = db.prepare(
    "SELECT id FROM projects WHERE lower(name)=lower(?) OR lower(name)=lower(?) OR lower(workspace)=lower(?) OR lower(workspace) LIKE lower(?)"
  ).get(key, key.replace(/-/g, " "), key, `%/${key}`) as { id: number } | undefined;
  if (!p) return NextResponse.json({ error: `project '${project}' nggak ada` }, { status: 404 });
  const day = todayWIB();
  db.prepare("INSERT INTO cron_events (project_id, cron_name, day, status, detail) VALUES (?,?,?,?,?)")
    .run(p.id, cron_name.trim(), day, status, (detail ?? "").slice(0, 500));
  return NextResponse.json({ ok: true });
}
