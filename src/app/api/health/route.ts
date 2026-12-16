import { NextResponse } from "next/server";
import db from "@/lib/db";

// publik (daftar PUBLIC di src/proxy.ts) — dipakai heartbeat + monitoring eksternal.
// P3 (9 Des): tambah hitungan screener. Angka agregat saja; query dibungkus try
// supaya health tidak pernah 500 gara-gara DB terkunci.
export async function GET() {
  const out: Record<string, unknown> = { ok: true, service: "airdrop-tracker", ts: new Date().toISOString() };
  try {
    const day = new Date().toISOString().slice(0, 10);
    const rej = db.prepare("SELECT COUNT(*) n FROM screen_rejects WHERE at >= ?").get(day) as { n: number };
    const res = db.prepare("SELECT COUNT(*) n FROM screen_rejects WHERE rescued = 1 AND at >= ?").get(day) as { n: number };
    const gates = db.prepare("SELECT gate, COUNT(*) n FROM screen_rejects WHERE at >= ? GROUP BY gate").all(day) as Array<{ gate: string; n: number }>;
    out.screen = { rejectsToday: rej.n, rescuedToday: res.n, byGate: Object.fromEntries(gates.map((g) => [g.gate, g.n])) };
  } catch { /* DB belum siap / terkunci — health tetap ok */ }
  return NextResponse.json(out);
}
