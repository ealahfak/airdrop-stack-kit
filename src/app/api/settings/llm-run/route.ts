import { NextResponse } from "next/server";
import { spawn } from "child_process";
import { chmod, mkdir, readFile, rm, stat, writeFile } from "fs/promises";
import path from "path";

// POST /api/settings/llm-run — jalankan script cron sekali sekarang, ASYNC.
// Dulu: execFile blocking 550s → request HTTP menggantung, tombol UI mati.
// Sekarang: spawn detached, bash menulis .log + .rc; GET mem-poll hasilnya.
// "Masih jalan" dinilai dari PID hidup (.pid), bukan umur file log — sisa file
// dari run yang mati tak lagi mengunci tombol 15 menit.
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
    return NextResponse.json({ ok: false, error: "fn harus: enrich | missions | eval" }, { status: 400 });
  }
  if (await isRunning(fn)) return NextResponse.json({ ok: true, fn, running: true, already: true });

  // data/jobs bisa hilang (clone baru / dibersihkan) — tanpa ini redirect bash gagal senyap.
  await mkdir(JOBS, { recursive: true });
  await chmod(JOBS, 0o700).catch(() => {}); // log bisa memuat potongan prompt/kartu
  await rm(rcPath(fn), { force: true });
  await rm(pidPath(fn), { force: true });

  // -u: log mengalir selama proses jalan (tanpa ini python buffer blok → log kosong sampai selesai).
  // Bash menulis rc apa pun hasilnya; cwd /tmp supaya tak mengotori repo.
  const child = spawn(
    "/bin/bash",
    ["-c", `cd /tmp && /usr/bin/python3 -u ${script} > ${logPath(fn)} 2>&1; echo $? > ${rcPath(fn)}`],
    { detached: true, stdio: "ignore" },
  );
  child.unref();
  if (!child.pid) return NextResponse.json({ ok: false, fn, error: "spawn gagal (bash/python tak ada)" }, { status: 500 });
  await writeFile(pidPath(fn), String(child.pid));
  return NextResponse.json({ ok: true, fn, running: true, pid: child.pid });
}

export async function GET(req: Request) {
  const fn = new URL(req.url).searchParams.get("fn") ?? "";
  if (!SCRIPTS[fn]) return NextResponse.json({ error: "fn harus: enrich | missions | eval" }, { status: 400 });

  let rc: number | null = null;
  try {
    const raw = (await readFile(rcPath(fn), "utf8")).trim();
    // Number("") === 0 → file rc kosong/setengah-tertulis tidak boleh dibaca "sukses".
    const n = Number(raw);
    rc = raw !== "" && Number.isInteger(n) ? n : null;
  } catch {
    /* rc belum ada = masih jalan atau mati */
  }
  const out = await readFile(logPath(fn), "utf8").catch(() => "");
  const tail = out.slice(-800);
  if (rc !== null) {
    await rm(pidPath(fn), { force: true });
    return NextResponse.json({ fn, running: false, ok: rc === 0, rc, output: tail || "(sunyi — nol yang layak)" });
  }
  if (await isRunning(fn)) {
    const age = await stat(logPath(fn)).then((s) => (Date.now() - s.mtimeMs) / 1000).catch(() => 0);
    return NextResponse.json({ fn, running: true, elapsed: Math.round(age) });
  }
  return NextResponse.json({
    fn,
    running: false,
    ok: false,
    output: tail || "proses hilang tanpa rc (mati sebelum selesai)",
  });
}

async function isRunning(fn: string) {
  const pid = Number((await readFile(pidPath(fn), "utf8").catch(() => "")).trim());
  if (!Number.isInteger(pid) || pid <= 0) return false;
  try {
    process.kill(pid, 0); // signal 0 = cek hidup, tidak membunuh
    return true;
  } catch {
    return false;
  }
}
