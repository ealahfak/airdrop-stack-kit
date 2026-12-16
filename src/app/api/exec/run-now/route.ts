import { NextResponse } from "next/server";
import { spawn } from "child_process";
import fs from "fs";
import path from "path";

// POST /api/exec/run-now — jalankan gate + hat-exec SEKARANG (tanpa nunggu cron 15m).
//
// G1: WAJIB lewat hat-exec-gated.sh. Dulu route ini memanggil hat-exec.py langsung,
// jadi gate drift repo↔live + suite 31 kasus terlewati di jalur manual.
// G5: proses di-spawn detached dan route hanya menunggu MAX_WAIT_MS. Request yang
// selesai (atau browser ditutup) tidak membunuh eksekusi — dulu `execFile` timeout
// 480s bisa memotong run di tengah lalu meninggalkan exec_lock 900s.

const ROOT = process.env.HAT_REPO_DIR ?? path.resolve(process.cwd());
const GATE = process.env.HAT_GATE_SH ?? "./scripts/hat-exec-gated.sh";
const LOG_DIR = path.join(ROOT, "data", "logs");
const MAX_WAIT_MS = 240_000; // tipikal: suite 15s + run 60–120s; lewat ini = masih jalan
const TAIL = 1200;

export async function POST() {
  const log = path.join(LOG_DIR, `run-now-${new Date().toISOString().replace(/[:.]/g, "-")}.log`);
  try {
    fs.mkdirSync(LOG_DIR, { recursive: true });
    const fd = fs.openSync(log, "a");
    // detached:true = Node sendiri yang setsid → bash jadi session leader, dan
    // `child.exitCode` tetap kode GATE (pakai binary `setsid` justru fork: exit 0
    // dalam 10 ms, hasil gate-nya hilang).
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
          ? "(sunyi — gate lolos, nol yang layak dieksekusi / nol kartu acc)"
          : `masih berjalan di background — log: ${log}`),
      log,
    });
  } catch (e: unknown) {
    return NextResponse.json({ ok: false, output: `spawn gate gagal: ${(e as Error).message}` });
  }
}
