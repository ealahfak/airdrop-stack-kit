import { NextResponse } from "next/server";
import { execFile } from "child_process";
import { promisify } from "util";

const exec = promisify(execFile);

// POST /api/settings/aa-llm-test — tombol "Uji koneksi AA" di Setelan.
// Proba langsung harness LLM airdrop-agent (humanize.llm) dengan env GRIND_* dari
// settings aa_llm_* — bukan tebakan. Mirip llm-test tapi khusus jalur AA.
export async function POST(req: Request) {
  try {
    // {all:true} -> uji keempat jalur LLM (chat/radar/step/dsl), bukan satu ping.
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
