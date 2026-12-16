import { NextResponse } from "next/server";
import db from "@/lib/db";

// F2 — pick ONE card-source driver (anti double-scan, decision 0b #3/#6).
// gate_scanner = poll+screen existing (monitored_chat).
// radar = aa radar scan (radar_sources termasuk chat tracker).
// The `driver` setting = the SOURCE driver auto mode uses. Poll (& cron radar)
// read this setting: when radar, poll does NOT screen chats listed in radar_sources.
const VALID = new Set(["gate_scanner", "radar"]);

function get(): string {
  return (db.prepare("SELECT value FROM settings WHERE key='driver'").get() as { value?: string } | undefined)?.value ?? "gate_scanner";
}

export async function GET() {
  return NextResponse.json({ ok: true, driver: get() });
}

export async function POST(req: Request) {
  try {
    const body = await req.json();
    const driver = body?.driver as string | undefined;
    if (!driver || !VALID.has(driver)) {
      return NextResponse.json({ error: "driver must be gate_scanner|radar" }, { status: 400 });
    }
    db.prepare("INSERT OR REPLACE INTO settings(key,value) VALUES('driver',?)").run(driver);
    return NextResponse.json({ ok: true, driver });
  } catch (e: any) {
    return NextResponse.json({ error: `failed: ${e.message}` }, { status: 500 });
  }
}
