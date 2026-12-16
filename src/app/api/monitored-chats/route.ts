import { NextResponse } from "next/server";
import db from "@/lib/db";

// Chat whitelist (K11): curated from the UI. key = monitored_chat:<chatKey>.
export async function GET() {
  const rows = db.prepare("SELECT key, value FROM settings WHERE key LIKE 'monitored_chat:%' ORDER BY key").all() as Array<{ key: string; value: string }>;
  return NextResponse.json({ chats: rows.map((r) => ({ key: r.key.slice("monitored_chat:".length), title: r.value })) });
}

export async function POST(req: Request) {
  const { action, key, title } = (await req.json().catch(() => ({}))) as { action?: string; key?: string; title?: string };
  if (!key || !/^[a-zA-Z0-9_\-]+$/.test(key)) return NextResponse.json({ error: "key required (username without @ / numeric id)" }, { status: 400 });
  const full = `monitored_chat:${key.toLowerCase()}`;
  if (action === "add") {
    db.prepare("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)").run(full, title ?? key);
  } else if (action === "remove") {
    db.prepare("DELETE FROM settings WHERE key = ?").run(full);
  } else {
    return NextResponse.json({ error: "action add/remove" }, { status: 400 });
  }
  return NextResponse.json({ ok: true });
}
