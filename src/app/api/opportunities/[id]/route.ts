import { NextResponse } from "next/server";
import db from "@/lib/db";
import { tgGroupLink, tgMessageLink } from "@/lib/cardDetail";

// GET detail 1 kartu · DELETE kartu permanen (paritas v1).
// GET menambah `source` + `verdict` (aditif; konsumen lama membaca `card`).
export async function GET(_req: Request, ctx: { params: Promise<{ id: string }> }) {
  const { id } = await ctx.params;
  const cid = Number(id);
  const card = db.prepare("SELECT * FROM opportunities WHERE id=?").get(cid) as
    | { id: number; chat?: string; tg_msg_id?: number }
    | undefined;
  if (!card) return NextResponse.json({ error: "kartu nggak ada" }, { status: 404 });

  // Sumber pesan: baris messages bisa sudah terpangkas retensi 7 hari — jangan
  // gagal, cukup tandai in_archive=false dan tetap sediakan link Telegram.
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
  // Dulu: kartu dihapus, project.opp_id menunjuk baris mati → link "garapan" yatim.
  const orphans = db.prepare("SELECT id FROM projects WHERE opp_id=?").all(cardId) as Array<{ id: number }>;
  const r = db.prepare("DELETE FROM opportunities WHERE id=?").run(cardId);
  if (!r.changes) return NextResponse.json({ error: "kartu nggak ada" }, { status: 404 });
  if (orphans.length) db.prepare("UPDATE projects SET opp_id=NULL, updated_at=datetime('now') WHERE opp_id=?").run(cardId);
  return NextResponse.json({ ok: true, unlinked_projects: orphans.map((o) => o.id) });
}
