import { NextResponse } from "next/server";
import { sendTelegram } from "@/lib/notify";

// Three-flavour test notification (v1 parity): plain / digest / jobs.
const PREVIEW: Record<string, string> = {
  plain: "🔔 <b>Test notification</b> — the tracker → Telegram path works.",
  digest: "🌅 <b>Morning digest preview</b>\n8 new cards · 2 active jobs · all jobs alive",
  garapan: "🎯 <b>Jobs reminder</b>\n3 tasks pending today — 1 project untouched.",
};

export async function POST(req: Request) {
  const kind = new URL(req.url).searchParams.get("kind") ?? "plain";
  const text = PREVIEW[kind];
  if (!text) return NextResponse.json({ error: "kind plain|digest|garapan" }, { status: 400 });
  const ok = await sendTelegram(text);
  return NextResponse.json({ ok, kind }, { status: ok ? 200 : 502 });
}
