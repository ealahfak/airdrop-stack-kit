import { NextResponse } from "next/server";
import db from "@/lib/db";
import { pollChats } from "@/lib/tgUser";

// Deep scan: tarik history panjang (400/chat) dari whitelist — isi arsip buzz.
export async function POST() {
  const r = await pollChats(20, true);
  if (r.sessionLost) return NextResponse.json({ ok: false, error: "sesi userbot hilang — login ulang" }, { status: 400 });
  return NextResponse.json({ ok: true, scanned: r.messages.length, newMessages: r.newCount, error: r.error });
}

// Hapus seluruh arsip pesan (mulai-bersih manual — kartu tetap ada, buzz kosong).
// Dulu 1 klik = 1000+ pesan buzz hilang tanpa jejak. Sekarang wajib ?confirm=1.
export async function DELETE(req: Request) {
  const url = new URL(req.url);
  if (url.searchParams.get("confirm") !== "1") {
    const n = (db.prepare("SELECT COUNT(*) AS n FROM messages").get() as { n: number }).n;
    return NextResponse.json({ error: `hapus ${n} pesan arsip? tambah ?confirm=1`, count: n }, { status: 400 });
  }
  const r = db.prepare("DELETE FROM messages").run();
  return NextResponse.json({ ok: true, deleted: r.changes });
}
