import { NextResponse } from "next/server";
import { execFile } from "child_process";
import { promisify } from "util";

const exec = promisify(execFile);

// POST /api/settings/llm-test — tombol UJI di Setelan → LLM.
// Jalankan probe LLM (provider+model aktif dari settings) via script repo.
// Probe = panggilan nyata 1x ("balas OK") — bukan dummy.
export async function POST() {
  try {
    const { stdout } = await exec("/usr/bin/python3", ["./scripts/llm-probe.py"], { timeout: 90_000 });
    const d = JSON.parse(stdout);
    return NextResponse.json({ ok: true, ...d });
  } catch (e: unknown) {
    const msg = e instanceof Error ? e.message : String(e);
    return NextResponse.json({ ok: false, verdict: "RUSAK", error: msg.slice(0, 200) }, { status: 200 });
  }
}
