import { NextResponse } from "next/server";
import db from "@/lib/db";
import { AA_HOME, AA_BIN } from "@/lib/aaHome";

// mode_state = sumber kebenaran mode semi/auto (standby|semi|auto|off).
// One `agent_mode` setting; ModeBanner (Agent semi + auto + Settings tabs) stays in sync.
const VALID = new Set(["off", "standby", "semi", "auto"]);

function get(): string {
  return (db.prepare("SELECT value FROM settings WHERE key='agent_mode'").get() as { value?: string } | undefined)?.value ?? "standby";
}

export async function GET() {
  const mode = get();
  return NextResponse.json({
    ok: true,
    mode,
    // the list locked by mode
    semi_locked: mode === "auto",
    auto_locked: mode === "semi",
    exec_enabled: (db.prepare("SELECT value FROM settings WHERE key='exec_enabled'").get() as { value?: string } | undefined)?.value ?? "0",
  });
}

// POST {mode} — atomik + mutual exclusion: semi→auto mematikan exec_enabled
// (hat-exec stops), auto→semi the other way. Race guard via UPDATE ... WHERE.
export async function POST(req: Request) {
  try {
    const body = await req.json();
    const want = body?.mode as string | undefined;
    if (!want || !VALID.has(want)) {
      return NextResponse.json({ error: "mode must be off|standby|semi|auto" }, { status: 400 });
    }
    // make sure the agent_mode row exists (if never set) — UPSERT seed
    db.prepare("INSERT OR IGNORE INTO settings(key,value) VALUES('agent_mode','standby')").run();
    const cur = get();
    if (want === cur) return NextResponse.json({ ok: true, mode: cur, unchanged: true });

    // A7 (7 Dec): check the aa mode FIRST, before the CAS. It used to check after → the CAS had
    // already written agent_mode=auto, the guard failed with 409, and the state was mode=auto WITHOUT
    // the guard (the autopilot cron ran even when turbo/unable). Checking first = a clean reject.
    if (want === "auto") {
      let aaMode = "";
      try {
        const { execFileSync } = await import("child_process");
        aaMode = JSON.parse(String(execFileSync(
          AA_BIN, ["mode"],
          { env: { ...process.env, AIRDROP_HOME: AA_HOME }, timeout: 15000 },
        )))?.data?.mode ?? "";
      } catch { /* aa unavailable → reject (fail-safe) */ }
      if (aaMode !== "balanced" && aaMode !== "safe") {
        return NextResponse.json(
          aaMode === "turbo"
            ? { error: "aa mode is TURBO — auto pilot refuses to activate. Set aa mode to balanced first (aa mode balanced)." }
            : { error: "failed to verify the aa mode (empty/read failure) — auto pilot refuses to activate." },
          { status: 409 },
        );
      }
    }

    // atomic compare-and-swap: wins only if the value has not changed since it was read.
    const r = db.prepare("UPDATE settings SET value=? WHERE key='agent_mode' AND value=?").run(want, cur);
    if (r.changes === 0) {
      return NextResponse.json({ error: "mode berubah bersamaan (race)" }, { status: 409 });
    }
    // Mutual exclusion of the two drivers: semi→auto turns off the semi executor; auto→semi
    // switch back (asymmetry before: switching back never re-enabled it).
    // P2 (7 Dec): a transition TO standby/off MUST also stop the executor (the UI promise
    // "Standby — nothing is running"), and a transition BACK to semi from
    // standby/off menyalakannya. Mode = satu sumber: executor mengikuti mode.
    if (want === "auto" || want === "standby" || want === "off") {
      db.prepare("UPDATE settings SET value='0' WHERE key='exec_enabled'").run();
    } else if (want === "semi" && cur !== "semi") {
      db.prepare("UPDATE settings SET value='1' WHERE key='exec_enabled'").run();
    }
    return NextResponse.json({ ok: true, mode: want, from: cur });
  } catch (e: any) {
    return NextResponse.json({ error: `failed: ${e.message}` }, { status: 500 });
  }
}
