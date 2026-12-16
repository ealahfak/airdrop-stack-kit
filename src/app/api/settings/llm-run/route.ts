import { NextResponse } from "next/server";
import { spawn } from "child_process";
import { chmod, mkdir, readFile, rm, stat, writeFile } from "fs/promises";
import path from "path";

// POST /api/settings/llm-run — run a cron script once now, ASYNC.
// Before: execFile blocking 550s → the HTTP request hung, the UI button was dead.
// Now: spawn detached, bash writes .log + .rc; GET polls the result.
// "Still running" is judged by a live PID (.pid), not log-file age — leftover files
// from a dead run no longer lock the button for 15 minutes.
const SCRIPTS: Record<string, string> = {
  enrich: "./scripts/hat-enrich.py",
  missions: "./scripts/hat-missions.py",
  eval: "./scripts/hat-eval.py",
};

const JOBS = path.join(process.cwd(), "data", "jobs");
const logPath = (fn: string) => path.join(JOBS, `llm-${fn}.log`);
const rcPath = (fn: string) => path.join(JOBS, `llm-${fn}.rc`);
const pidPath = (fn: string) => path.join(JOBS, `llm-${fn}.pid`);

export async function POST(req: Request) {
  const { fn } = (await req.json().catch(() => ({}))) as { fn?: string };
  const script = fn ? SCRIPTS[fn] : undefined;
  if (!fn || !script) {
    return NextResponse.json({ ok: false, error: "fn must be: enrich | missions | eval" }, { status: 400 });
  }
  if (await isRunning(fn)) return NextResponse.json({ ok: true, fn, running: true, already: true });

  // data/jobs can be missing (fresh clone / cleaned) — without this the bash redirect fails silently.
  await mkdir(JOBS, { recursive: true });
  await chmod(JOBS, 0o700).catch(() => {}); // the log may contain prompt/card fragments
  await rm(rcPath(fn), { force: true });
  await rm(pidPath(fn), { force: true });

  // -u: the log streams while the process runs (without it python buffers in blocks → empty log until it ends).
  // Bash writes the rc whatever the outcome; cwd /tmp so the repo stays clean.
  const child = spawn(
    "/bin/bash",
    ["-c", `cd /tmp && /usr/bin/python3 -u ${script} > ${logPath(fn)} 2>&1; echo $? > ${rcPath(fn)}`],
    { detached: true, stdio: "ignore" },
  );
  child.unref();
  if (!child.pid) return NextResponse.json({ ok: false, fn, error: "spawn failed (no bash/python)" }, { status: 500 });
  await writeFile(pidPath(fn), String(child.pid));
  return NextResponse.json({ ok: true, fn, running: true, pid: child.pid });
}

export async function GET(req: Request) {
  const fn = new URL(req.url).searchParams.get("fn") ?? "";
  if (!SCRIPTS[fn]) return NextResponse.json({ error: "fn must be: enrich | missions | eval" }, { status: 400 });

  let rc: number | null = null;
  try {
    const raw = (await readFile(rcPath(fn), "utf8")).trim();
    // Number("") === 0 → an empty/half-written rc file must not be read as "success".
    const n = Number(raw);
    rc = raw !== "" && Number.isInteger(n) ? n : null;
  } catch {
    /* no rc yet = still running or dead */
  }
  const out = await readFile(logPath(fn), "utf8").catch(() => "");
  const tail = out.slice(-800);
  if (rc !== null) {
    await rm(pidPath(fn), { force: true });
    return NextResponse.json({ fn, running: false, ok: rc === 0, rc, output: tail || "(silent — nothing worth reporting)" });
  }
  if (await isRunning(fn)) {
    const age = await stat(logPath(fn)).then((s) => (Date.now() - s.mtimeMs) / 1000).catch(() => 0);
    return NextResponse.json({ fn, running: true, elapsed: Math.round(age) });
  }
  return NextResponse.json({
    fn,
    running: false,
    ok: false,
    output: tail || "process vanished without an rc (died before finishing)",
  });
}

async function isRunning(fn: string) {
  const pid = Number((await readFile(pidPath(fn), "utf8").catch(() => "")).trim());
  if (!Number.isInteger(pid) || pid <= 0) return false;
  try {
    process.kill(pid, 0); // signal 0 = liveness check, does not kill
    return true;
  } catch {
    return false;
  }
}
