import { NextResponse } from "next/server";
import { sendTelegram } from "@/lib/notify";

// Test notif 3 rasa (paritas v1): plain / digest / garapan.
const PREVIEW: Record<string, string> = {
  plain: "🔔 <b>Tes notifikasi</b> — jalur tracker → Telegram jalan.",
  digest: "🌅 <b>Preview digest pagi</b>\n8 kartu baru · 2 garapan aktif · semua job hidup",
  garapan: "🎯 <b>Pengingat garapan</b>\n3 task nunggu hari ini — 1 project belum disentuh.",
};

export async function POST(req: Request) {
  const kind = new URL(req.url).searchParams.get("kind") ?? "plain";
  const text = PREVIEW[kind];
  if (!text) return NextResponse.json({ error: "kind plain|digest|garapan" }, { status: 400 });
  const ok = await sendTelegram(text);
  return NextResponse.json({ ok, kind }, { status: ok ? 200 : 502 });
}
