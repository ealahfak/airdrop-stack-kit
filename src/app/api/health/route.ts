import { NextResponse } from "next/server";
import db from "@/lib/db";

// public (the PUBLIC list in src/proxy.ts) — used by the heartbeat + external monitoring.
// P3 (9 Dec): add screener counts. Aggregate numbers only; the query is wrapped in try
// so health never returns 500 because the DB is locked.
export async function GET() {
  const out: Record<string, unknown> = { ok: true, service: "airdrop-tracker", ts: new Date().toISOString() };
  try {
    const day = new Date().toISOString().slice(0, 10);
    const rej = db.prepare("SELECT COUNT(*) n FROM screen_rejects WHERE at >= ?").get(day) as { n: number };
    const res = db.prepare("SELECT COUNT(*) n FROM screen_rejects WHERE rescued = 1 AND at >= ?").get(day) as { n: number };
    const gates = db.prepare("SELECT gate, COUNT(*) n FROM screen_rejects WHERE at >= ? GROUP BY gate").all(day) as Array<{ gate: string; n: number }>;
    out.screen = { rejectsToday: rej.n, rescuedToday: res.n, byGate: Object.fromEntries(gates.map((g) => [g.gate, g.n])) };
  } catch { /* DB not ready / locked — health stays ok */ }
  return NextResponse.json(out);
}
