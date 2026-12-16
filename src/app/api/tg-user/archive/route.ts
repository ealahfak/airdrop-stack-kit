import { NextResponse } from "next/server";
import db from "@/lib/db";
import { pollChats } from "@/lib/tgUser";

// Deep scan: pull the long history (400/chat) from the whitelist — fills the buzz archive.
export async function POST() {
  const r = await pollChats(20, true);
  if (r.sessionLost) return NextResponse.json({ ok: false, error: "userbot session lost — log in again" }, { status: 400 });
  return NextResponse.json({ ok: true, scanned: r.messages.length, newMessages: r.newCount, error: r.error });
}

// Delete the whole message archive (a manual clean slate — cards stay, buzz is empty).
// One click used to wipe 1000+ buzz messages without a trace. Now ?confirm=1 is required.
export async function DELETE(req: Request) {
  const url = new URL(req.url);
  if (url.searchParams.get("confirm") !== "1") {
    const n = (db.prepare("SELECT COUNT(*) AS n FROM messages").get() as { n: number }).n;
    return NextResponse.json({ error: `delete ${n} archived messages? add ?confirm=1`, count: n }, { status: 400 });
  }
  const r = db.prepare("DELETE FROM messages").run();
  return NextResponse.json({ ok: true, deleted: r.changes });
}
