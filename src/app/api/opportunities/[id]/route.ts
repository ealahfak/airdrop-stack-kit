import { NextResponse } from "next/server";
import db from "@/lib/db";
import { tgGroupLink, tgMessageLink } from "@/lib/cardDetail";

// GET one card's detail · DELETE the card permanently (v1 parity).
// GET adds `source` + `verdict` (additive; old consumers read `card`).
export async function GET(_req: Request, ctx: { params: Promise<{ id: string }> }) {
  const { id } = await ctx.params;
  const cid = Number(id);
  const card = db.prepare("SELECT * FROM opportunities WHERE id=?").get(cid) as
    | { id: number; chat?: string; tg_msg_id?: number }
    | undefined;
  if (!card) return NextResponse.json({ error: "card not found" }, { status: 404 });

  // Source message: the messages row may already be trimmed by 7-day retention — do not
  // fail, just mark in_archive=false and still provide the Telegram link.
  const msg = card.chat && card.tg_msg_id
    ? (db.prepare("SELECT date,reactions,replies FROM messages WHERE chat=? AND msg_id=?")
        .get(card.chat, card.tg_msg_id) as { date: string; reactions: number; replies: number } | undefined)
    : undefined;
  const source = {
    chat: card.chat ?? "",
    msg_id: card.tg_msg_id ?? null,
    in_archive: Boolean(msg),
    date: msg?.date ?? null,
    reactions: msg?.reactions ?? null,
    replies: msg?.replies ?? null,
    message_link: tgMessageLink(card.chat, card.tg_msg_id),
    group_link: tgGroupLink(card.chat),
  };

  const raw = db.prepare("SELECT value FROM settings WHERE key=?").get(`validate:${cid}`) as
    | { value: string } | undefined;
  let verdict: unknown = null;
  if (raw?.value) {
    try {
      verdict = JSON.parse(raw.value);
    } catch {
      verdict = { verdict: "tak terbaca" };
    }
  }

  return NextResponse.json({ card, source, verdict });
}

export async function DELETE(_req: Request, ctx: { params: Promise<{ id: string }> }) {
  const { id } = await ctx.params;
  const cardId = Number(id);
  // Before: the card was deleted while project.opp_id pointed at a dead row → an orphan "garapan" link.
  const orphans = db.prepare("SELECT id FROM projects WHERE opp_id=?").all(cardId) as Array<{ id: number }>;
  const r = db.prepare("DELETE FROM opportunities WHERE id=?").run(cardId);
  if (!r.changes) return NextResponse.json({ error: "card not found" }, { status: 404 });
  if (orphans.length) db.prepare("UPDATE projects SET opp_id=NULL, updated_at=datetime('now') WHERE opp_id=?").run(cardId);
  return NextResponse.json({ ok: true, unlinked_projects: orphans.map((o) => o.id) });
}
