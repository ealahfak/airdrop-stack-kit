import { NextResponse } from "next/server";
import db from "@/lib/db";

// F2 — toggle antrean parkir-ACC (keputusan 0b #2 + putaran #3 6 Des).
// auto_autoapprove: ON (default, aman) = project auto MASUK antrean
// "pending approval AA" — TIDAK langsung dikerjakan sampai operator ACC.
// OFF = mode auto langsung mengerjakan (tanpa parkir-ACC) bila aa dianggap aman.
// DEFAULT = ON (aman) per keputusan operator 0b #5: "Default OFF→ON dulu (aman)".
function get(): boolean {
  const v = (db.prepare("SELECT value FROM settings WHERE key='auto_autoapprove'").get() as { value?: string } | undefined)?.value;
  return v === undefined || v === "1"; // absent = ON (aman)
}

export async function GET() {
  return NextResponse.json({ ok: true, auto_autoapprove: get() });
}

export async function POST(req: Request) {
  try {
    const body = await req.json();
    const v = Boolean(body?.value);
    db.prepare("INSERT OR REPLACE INTO settings(key,value) VALUES('auto_autoapprove',?)").run(v ? "1" : "0");
    return NextResponse.json({ ok: true, auto_autoapprove: v });
  } catch (e: any) {
    return NextResponse.json({ error: `gagal: ${e.message}` }, { status: 500 });
  }
}
