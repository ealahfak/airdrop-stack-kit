import { NextResponse } from "next/server";
import { execFile } from "child_process";
import { promisify } from "util";
import db from "@/lib/db";
import { AA_HOME, AA_BIN } from "@/lib/aaHome";

const execFileP = promisify(execFile);

// F3 — jalan kan satu `aa autopilot tick` (manual) dari tombol "tick sekarang".
// GUARD mode_state: hanya jalan kalau mode=auto (cron aa-autopilot.sh pakai guard
// yang sama; route ini mencegah tombol manual dipakai di luar mode auto).
function mode(): string {
  return (db.prepare("SELECT value FROM settings WHERE key='agent_mode'").get() as { value?: string } | undefined)?.value ?? "standby";
}

export async function POST() {
  if (mode() !== "auto") {
    return NextResponse.json({ ok: false, error: "mode bukan auto — nyalakan Auto Pilot dulu" }, { status: 409 });
  }
  try {
    const { stdout, stderr } = await execFileP(AA_BIN, ["autopilot", "tick"], {
      timeout: 120000,
      env: { ...process.env, AIRDROP_HOME: AA_HOME },
    });
    const raw = (stdout || stderr || "").trim();
    let data: any = null;
    if (raw.startsWith("{")) {
      try {
        const j = JSON.parse(raw);
        data = { ok: !!j.ok, data: j.data, error: j.error ?? null };
      } catch {}
    }
    return NextResponse.json({ ok: true, run: data ?? { raw: raw.slice(0, 300) } });
  } catch (e: any) {
    const err = (e.message || "tick gagal").slice(0, 300);
    return NextResponse.json({ ok: false, error: err, raw: ((e.stdout || e.stderr) as string | undefined)?.slice(0, 300) ?? "" }, { status: 500 });
  }
}

function path_join(...p: string[]) {
  const { join } = require("path") as typeof import("path");
  return join(...p);
}
