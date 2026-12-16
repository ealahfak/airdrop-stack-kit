import { NextResponse } from "next/server";
import { spawn } from "child_process";
import fs from "fs";
import path from "path";

// POST /api/exec/run-now — run the gate + hat-exec NOW (without waiting for the 15m cron).
//
// G1: MUST go through hat-exec-gated.sh. This route used to call hat-exec.py directly,
// so the repo↔live drift gate + the 31-case suite were skipped on the manual path.
// G5: the process is spawned detached and the route waits only MAX_WAIT_MS. A request that
// finishes (or a closed browser) does not kill the execution — `execFile` timing out at
// 480s used to cut the run in half and leave a 900s exec_lock behind.

const ROOT = process.env.HAT_REPO_DIR ?? path.resolve(process.cwd());
const GATE = process.env.HAT_GATE_SH ?? "./scripts/hat-exec-gated.sh";
const LOG_DIR = path.join(ROOT, "data", "logs");
const MAX_WAIT_MS = 240_000; // typical: suite 15s + run 60–120s; beyond that = still running
const TAIL = 1200;

export async function POST() {
  const log = path.join(LOG_DIR, `run-now-${new Date().toISOString().replace(/[:.]/g, "-")}.log`);
  try {
    fs.mkdirSync(LOG_DIR, { recursive: true });
    const fd = fs.openSync(log, "a");
    // detached:true = Node calls setsid itself → bash becomes the session leader, and
    // `child.exitCode` stays the GATE code (using the `setsid` binary forks instead: it exits 0
    // within 10 ms and the gate result is lost).
    const child = spawn("/bin/bash", [GATE], {
      cwd: ROOT,
      detached: true,
      stdio: ["ignore", fd, fd],
      env: { ...process.env, HAT_REPO: ROOT },
    });
    fs.closeSync(fd);
    child.unref();

    const deadline = Date.now() + MAX_WAIT_MS;
    while (child.exitCode === null && Date.now() < deadline) {
      await new Promise((r) => setTimeout(r, 1000));
    }
    const done = child.exitCode !== null;
    const out = fs.existsSync(log) ? fs.readFileSync(log, "utf8").slice(-TAIL) : "";
    return NextResponse.json({
      ok: done ? child.exitCode === 0 : true,
      running: !done,
      output:
        out ||
        (done
          ? "(silent — gate passed, nothing worth executing / no acc cards)"
          : `still running in the background — log: ${log}`),
      log,
    });
  } catch (e: unknown) {
    return NextResponse.json({ ok: false, output: `spawn gate failed: ${(e as Error).message}` });
  }
}
