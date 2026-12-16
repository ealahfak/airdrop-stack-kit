import { NextResponse } from "next/server";
import db from "@/lib/db";
import { todayWIB, wibDaySql } from "@/lib/day";

// F5a — the exec queue for hat-exec (protected by the Bearer proxy via /api/exec/*)
export async function GET() {
  const s = (k: string) =>
    (db.prepare("SELECT value FROM settings WHERE key=?").get(k) as { value: string } | undefined)?.value;
  const cards = db.prepare(
    "SELECT id, name, chat, links_json, body, quest_type, tier, updated_at FROM opportunities WHERE status='acc' ORDER BY updated_at LIMIT 10",
  ).all() as Array<Record<string, unknown>>;
  const today = todayWIB();
  const win = wibDaySql("updated_at", today);
  const row = db.prepare(
    `SELECT COUNT(*) AS n FROM opportunities WHERE status='done' AND ${win.sql} AND json_extract(proof_json,'$.via')='exec'`,
  ).get(...win.params) as { n: number } | undefined;
  return NextResponse.json({
    ok: true,
    enabled: s("exec_enabled") === "1",
    identity: s("exec_identity") ?? "executor1",
    daily_max: Number(s("exec_daily_max") ?? 5),
    done_today: row?.n ?? 0,
    lock: Number(s("exec_lock") ?? 0),
    server_time: new Date().toISOString(),
    cards,
  });
}
