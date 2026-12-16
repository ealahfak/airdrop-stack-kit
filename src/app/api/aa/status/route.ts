import { NextResponse } from "next/server";
import { execFile } from "child_process";
import { promisify } from "util";
import fs from "fs";
import path from "path";
import { AA_HOME, AA_BIN } from "@/lib/aaHome";

const execFileP = promisify(execFile);
// aa helper — every operation goes through the CLI (aa) so there is one source of truth
// (the envelope contract), not by reading internal files.

async function aa(args: string[]): Promise<{ ok: boolean; data: any; error?: string }> {
  try {
    const { stdout } = await execFileP(AA_BIN, args, {
      timeout: 30000,
      env: { ...process.env, AIRDROP_HOME: AA_HOME },
    });
    const j = JSON.parse(stdout);
    return { ok: !!j.ok, data: j.data ?? null, error: j.error ?? undefined };
  } catch (e: any) {
    // the aa envelope can still return JSON when exit != 0 (Denied etc.)
    if (e.stdout) {
      try {
        const j = JSON.parse(e.stdout);
        return { ok: !!j.ok, data: j.data ?? null, error: j.error ?? e.message };
      } catch {}
    }
    return { ok: false, data: null, error: (e.stderr || e.stdout || e.message || "aa error").toString().slice(0, 300) };
  }
}

// Summarise aa state for the dashboard (no secrets; the gate shows only count+age, the code stays on TG).
export async function GET() {
  const mode = await aa(["mode"]);
  const status = await aa(["status"]);
  const plan = await aa(["autopilot", "plan"]);
  const list = await aa(["quest", "list"]);

  // quest pool per status (aa quest list → data.quests)
  let quests: Record<string, number> = {};
  try {
    const src = (list.data?.quests ?? []) as any[];
    quests = src.reduce((acc: Record<string, number>, q: any) => {
      const st = q.status ?? "unknown";
      acc[st] = (acc[st] ?? 0) + 1;
      return acc;
    }, {});
  } catch {}

  // pending gate: read the aa DB read-only
  let gatesPending = 0;
  try {
    const db = new (await import("better-sqlite3").then((m) => m.default))(
      path.join(AA_HOME, "data", "state.sqlite3"),
      { readonly: true, fileMustExist: true },
    );
    try {
      gatesPending = (db.prepare("SELECT COUNT(*) c FROM gates WHERE status='pending'").get() as any)?.c ?? 0;
    } finally {
      db.close();
    }
  } catch {}

  const identity = status.data?.wallet_label ?? "executor1";
  return NextResponse.json({
    ok: true,
    aa_mode: mode.data?.mode ?? null,
    kill: !!status.data?.guard?.kill,
    wallet_mode: status.data?.wallet_mode ?? null,
    wallet_label: status.data?.wallet_label ?? null,
    wallets: status.data?.wallets ?? null,
    identity,
    autopilot: plan.data ?? null,
    quests,
    quest_items_count: (list.data?.quests ?? []).length,
    gates_pending: gatesPending,
    ts: new Date().toISOString(),
  });
}
