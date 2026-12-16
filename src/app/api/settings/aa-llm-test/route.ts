import { NextResponse } from "next/server";
import { execFile } from "child_process";
import { promisify } from "util";

const exec = promisify(execFile);

// POST /api/settings/aa-llm-test — the "Test AA connection" button in Settings.
// Probes the airdrop-agent LLM harness directly (humanize.llm) with the GRIND_* env from
// the aa_llm_* settings — not a guess. Similar to llm-test but specific to the AA path.
export async function POST(req: Request) {
  try {
    // {all:true} -> test all four LLM lanes (chat/radar/step/dsl), not a single ping.
    const body = (await req.json().catch(() => ({}))) as { all?: boolean };
    const args = ["./scripts/aa-llm-probe.py"];
    if (body?.all) args.push("--all");
    const { stdout } = await exec("python3", args,
      { timeout: body?.all ? 180_000 : 120_000 });
    const d = JSON.parse(stdout);
    return NextResponse.json({ ok: true, ...d });
  } catch (e: unknown) {
    const msg = e instanceof Error ? e.message : String(e);
    return NextResponse.json({ ok: false, verdict: "RUSAK", error: msg.slice(0, 200) }, { status: 200 });
  }
}
