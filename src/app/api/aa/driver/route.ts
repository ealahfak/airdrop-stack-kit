import { NextResponse } from "next/server";
import db from "@/lib/db";

// F2 — pilih SATU driver sumber kartu (anti double-scan, keputusan 0b #3/#6).
// gate_scanner = poll+screen existing (monitored_chat).
// radar = aa radar scan (radar_sources termasuk chat tracker).
// Setting `driver` = SUMBER driver yang dipakai mode auto. Poll (& cron radar)
// baca setting ini: kalau radar, poll TIDAK screen chat yang ada di radar_sources.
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
      return NextResponse.json({ error: "driver harus gate_scanner|radar" }, { status: 400 });
    }
    db.prepare("INSERT OR REPLACE INTO settings(key,value) VALUES('driver',?)").run(driver);
    return NextResponse.json({ ok: true, driver });
  } catch (e: any) {
    return NextResponse.json({ error: `gagal: ${e.message}` }, { status: 500 });
  }
}
