import { NextResponse } from "next/server";
import db from "@/lib/db";

// GET /api/exec/research — Analysis tab data: the research queue + per-card reports.
// Sumber: settings research_queue + research:<id> + research_history:<id> + opportunities.
export async function GET() {
  const qRow = db.prepare("SELECT value FROM settings WHERE key='research_queue'").get() as { value?: string } | undefined;
  const queue = (qRow?.value ?? "").split(",").map((x) => parseInt(x.trim())).filter((n) => !isNaN(n) && n > 0);

  // Shown cards = those with research OR those currently queued.
  // Only research:* before → queued cards not yet researched (and broken JSON rows) vanished silently.
  const keys = db.prepare("SELECT key, value FROM settings WHERE key LIKE 'research:%' AND key != 'research_queue'").all() as Array<{ key: string; value: string }>;
  const raw = new Map<number, string>();
  for (const k of keys) {
    const cid = parseInt(k.key.replace("research:", ""));
    if (!isNaN(cid)) raw.set(cid, k.value);
  }
  // acc cards must be shown too — they are candidates waiting on the operator's decision
  const accRows = db.prepare("SELECT id FROM opportunities WHERE status='acc'").all() as Array<{ id: number }>;
  const ids = Array.from(new Set<number>([...raw.keys(), ...queue, ...accRows.map((r) => r.id)])).sort((a, b) => a - b);
  const items: Array<Record<string, unknown>> = [];
  const corrupt: number[] = [];
  for (const cid of ids) {
    const val = raw.get(cid);
    let d: Record<string, unknown> = {};
    let rusak = false;
    if (val !== undefined) {
      try { d = JSON.parse(val) as Record<string, unknown>; } catch { rusak = true; corrupt.push(cid); }
    }
    const belum = val === undefined;
    const card = db.prepare("SELECT name, tier, status FROM opportunities WHERE id=?").get(cid) as { name?: string; tier?: string; status?: string } | undefined;
    let hist: Array<Record<string, unknown>> = [];
    const hRow = db.prepare("SELECT value FROM settings WHERE key=?").get(`research_history:${cid}`) as { value?: string } | undefined;
    try { hist = JSON.parse(hRow?.value ?? "[]"); } catch {}
    items.push({
      id: cid,
      rusak,
      belum,
      name: card?.name ?? d.name ?? `#${cid}`,
      tier: card?.tier ?? "",
      status_kartu: card?.status ?? "",
      in_queue: queue.includes(cid),
      verdict: (d.llm as Record<string, unknown> | undefined)?.verdict ?? "—",
      ringkasan: (d.llm as Record<string, unknown> | undefined)?.ringkasan ?? "",
      justifikasi: (d.llm as Record<string, unknown> | undefined)?.justifikasi ?? "",
      quest_terlewat: (d.llm as Record<string, unknown> | undefined)?.quest_terlewat ?? [],
      scam_flags: (d.llm as Record<string, unknown> | undefined)?.scam_flags ?? [],
      perubahan: (d.llm as Record<string, unknown> | undefined)?.perubahan ?? "",
      mentions: d.mentions ?? 0,
      chats: d.chats ?? 0,
      hype: d.hype ?? 0,
      age_days: d.age_days ?? 0,
      links: d.links ?? [],
      at: d.at ?? "",
      history: hist,
    });
  }
  // order: still-queued first, then newest
  items.sort((a, b) => (b.in_queue ? 1 : 0) - (a.in_queue ? 1 : 0) || String(b.at).localeCompare(String(a.at)));
  return NextResponse.json({ ok: true, queue, items, rusak: corrupt });
}

// POST /api/exec/research — aksi: { id, action: "cancel" | "research" }
// cancel   = an acc card is cancelled → back to 'new' + priority re-analysis
// research = force a re-research of the card (enters the priority queue)
export async function POST(req: Request) {
  const body = (await req.json().catch(() => ({}))) as { id?: number; action?: string };
  const id = body.id;
  if (!id || !["cancel", "research"].includes(body.action ?? "")) {
    return NextResponse.json({ error: "id + action (cancel|research) required" }, { status: 400 });
  }
  const card = db.prepare("SELECT id, name, status, queue, json_extract(proof_json,'$.repeat.daily') AS rep FROM opportunities WHERE id=?").get(id) as
    | { id: number; name: string; status: string; queue?: string | null; rep?: number | null }
    | undefined;
  if (!card) return NextResponse.json({ error: "card not found" }, { status: 404 });

  const qRow = db.prepare("SELECT value FROM settings WHERE key='research_queue'").get() as { value?: string } | undefined;
  const queue = (qRow?.value ?? "").split(",").map((x) => parseInt(x.trim())).filter((n) => !isNaN(n) && n > 0);

  if (body.action === "cancel") {
    if (card.status !== "acc") return NextResponse.json({ error: "card is not in acc status" }, { status: 400 });
    // Daily lane = a recurring routine that finished at least once. Cancelling here stops the routine,
    // not return it to Opportunities (operator: the card was already worked to completion).
    if (card.queue === "daily" || card.rep === 1) {
      db.prepare("UPDATE opportunities SET status='done', outcome='stopped by operator · daily routine' WHERE id=?").run(id);
      return NextResponse.json({ ok: true, action: "cancel", name: card.name, retired: true });
    }
    db.prepare("UPDATE opportunities SET status='new', llm_evaluated='reanalyze' WHERE id=?").run(id);
    if (!queue.includes(id)) queue.unshift(id); // to the front of the priority
    db.prepare("INSERT OR REPLACE INTO settings (key, value) VALUES ('research_queue', ?)").run(queue.join(","));
    return NextResponse.json({ ok: true, action: "cancel", name: card.name });
  }
  // research
  if (!queue.includes(id)) queue.unshift(id);
  db.prepare("INSERT OR REPLACE INTO settings (key, value) VALUES ('research_queue', ?)").run(queue.join(","));
  return NextResponse.json({ ok: true, action: "research", name: card.name });
}
