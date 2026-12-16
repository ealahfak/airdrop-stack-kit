import { NextResponse } from "next/server";
import db from "@/lib/db";

// PATCH: edit title/freq/link · DELETE: delete the task.
export async function PATCH(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const { id } = await ctx.params;
  const t = db.prepare("SELECT id FROM tasks WHERE id=?").get(Number(id));
  if (!t) return NextResponse.json({ error: "task nggak ada" }, { status: 404 });
  const body = (await req.json().catch(() => ({}))) as { title?: string; freq?: string; link?: string | null };
  if (body.title !== undefined) db.prepare("UPDATE tasks SET title=? WHERE id=?").run(body.title.trim().slice(0, 120), Number(id));
  if (body.freq !== undefined) {
    const freq = body.freq === "once" || body.freq === "weekly" ? body.freq : "daily";
    db.prepare("UPDATE tasks SET freq=? WHERE id=?").run(freq, Number(id));
  }
  if (body.link !== undefined) db.prepare("UPDATE tasks SET link=? WHERE id=?").run(body.link ? String(body.link).slice(0, 300) : null, Number(id));
  return NextResponse.json({ ok: true });
}

export async function DELETE(_req: Request, ctx: { params: Promise<{ id: string }> }) {
  const { id } = await ctx.params;
  db.prepare("DELETE FROM tasks WHERE id=?").run(Number(id));
  return NextResponse.json({ ok: true });
}
