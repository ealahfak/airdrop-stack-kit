import { NextResponse } from "next/server";
import db from "@/lib/db";

// GET /api/updates — data for the 🔄 Update segment in Opportunities:
// per-job-project updates (projects.status='active') from the update:<pid> setting.
type UpdateItem = Record<string, unknown>;
export async function GET() {
  const projects = db.prepare("SELECT id, name, status, opp_id FROM projects WHERE status='active' ORDER BY id").all() as Array<{ id: number; name: string; opp_id?: number | null }>;
  const items: Array<Record<string, unknown>> = [];
  for (const p of projects) {
    const row = db.prepare("SELECT value FROM settings WHERE key=?").get(`update:${p.id}`) as { value?: string } | undefined;
    let updates: UpdateItem[] = [];
    try { updates = JSON.parse(row?.value ?? "[]"); } catch {}
    if (!updates.length) continue;
    const wmRow = db.prepare("SELECT value FROM settings WHERE key=?").get(`update_watermark:${p.id}`) as { value?: string } | undefined;
    const tierRow = p.opp_id ? db.prepare("SELECT tier FROM opportunities WHERE id=?").get(p.opp_id) as { tier?: string } | undefined : undefined;
    items.push({
      project_id: p.id,
      name: p.name,
      tier: tierRow?.tier ?? "",
      opp_id: p.opp_id ?? null,
      updates,
      watermark: wmRow?.value ?? "",
    });
  }
  items.sort((a, b) => String((b.updates as UpdateItem[]).at(-1)?.at).localeCompare(String((a.updates as UpdateItem[]).at(-1)?.at)));
  return NextResponse.json({ ok: true, items });
}
