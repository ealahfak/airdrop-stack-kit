import { NextResponse } from "next/server";
import db from "@/lib/db";
import { clampN } from "@/lib/cardDetail";

// GET /api/opportunities/<id>/context?n=3 — pesan sekitar kartu (baca-saja).
// Sumber: tabel messages (retensi 7 hari). Kalau baris sumber sudah terpangkas,
// balas kosong + alasan — halaman detail menampilkan catatan, bukan error.
export async function GET(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const { id } = await ctx.params;
  const cid = Number(id);
  const card = db.prepare("SELECT chat, tg_msg_id FROM opportunities WHERE id=?").get(cid) as
    | { chat?: string; tg_msg_id?: number } | undefined;
  if (!card) return NextResponse.json({ error: "kartu nggak ada" }, { status: 404 });

  const n = clampN(new URL(req.url).searchParams.get("n"), 10, 3);
  const chat = card.chat ?? "";
  const mid = Number(card.tg_msg_id ?? 0);
  if (!chat || !mid) {
    return NextResponse.json({ ok: true, messages: [], has_more: false, reason: "kartu tanpa sumber pesan" });
  }

  const target = db.prepare("SELECT msg_id, date, text, reactions FROM messages WHERE chat=? AND msg_id=?")
    .get(chat, mid) as { msg_id: number; date: string; text: string; reactions: number } | undefined;
  if (!target) {
    return NextResponse.json({ ok: true, messages: [], has_more: false, reason: "sumber sudah terpangkas retensi" });
  }

  const before = (db.prepare(
    "SELECT msg_id, date, text, reactions FROM messages WHERE chat=? AND msg_id<? ORDER BY msg_id DESC LIMIT ?")
    .all(chat, mid, n) as Array<{ msg_id: number; date: string; text: string; reactions: number }>).reverse();
  const after = db.prepare(
    "SELECT msg_id, date, text, reactions FROM messages WHERE chat=? AND msg_id>? ORDER BY msg_id ASC LIMIT ?")
    .all(chat, mid, n) as Array<{ msg_id: number; date: string; text: string; reactions: number }>;

  const messages = [...before, target, ...after].map((m) => ({
    msg_id: m.msg_id, date: m.date, text: m.text, reactions: m.reactions, is_target: m.msg_id === mid,
  }));

  const older = db.prepare("SELECT 1 FROM messages WHERE chat=? AND msg_id<? LIMIT 1")
    .get(chat, messages[0]?.msg_id ?? mid);
  const newer = db.prepare("SELECT 1 FROM messages WHERE chat=? AND msg_id>? LIMIT 1")
    .get(chat, messages[messages.length - 1]?.msg_id ?? mid);

  return NextResponse.json({ ok: true, n, messages, has_more: Boolean(older) || Boolean(newer) });
}
