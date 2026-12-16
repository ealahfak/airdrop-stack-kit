import { NextResponse } from "next/server";
import db from "@/lib/db";
import fs from "fs";
import path from "path";
import { spawn } from "child_process";

// V1 validation gate: a `valid` card (from 🚀 Auto) does NOT go straight into the queue.
// Here the operator can (a) ask the validator to check a card — one job at a
// time, (b) promote to `acc` once the verdict is ready, (c) cancel.
// Source of truth for the verdict: the `validate:<id>` setting written by scripts/hat-validate.py.
// Lock: the `validate_busy` setting — one row, no new table.

const ROOT = process.env.HAT_REPO_DIR ?? path.resolve(process.cwd());
const PY = "/usr/bin/python3";
const SCRIPT = path.join(ROOT, "scripts", "hat-validate.py");
const STALE_S = 1800; // 30 minutes → the lock counts as dead
const DB = path.join(ROOT, "data", "airdrop.db");
// Builder = a repo script (hat-build-template.py), not an interactive agent session:
// escalation uses the proven in-process LLM lane (scripts/provider_chain.py).
const BUILDER = path.join(ROOT, "scripts", "hat-build-template.py");

type Busy = { state: "idle" | "running"; id?: number; name?: string; pid?: number; started_at?: string; log?: string };

const sGet = (k: string) =>
  (db.prepare("SELECT value FROM settings WHERE key=?").get(k) as { value: string } | undefined)?.value;
const sSet = (k: string, v: string) =>
  db.prepare("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value").run(k, v);

function readBusy(): Busy {
  const raw = sGet("validate_busy");
  if (!raw) return { state: "idle" };
  try {
    const b = JSON.parse(raw) as Busy;
    if (b.state === "running" && b.started_at) {
      const age = (Date.now() - Date.parse(b.started_at)) / 1000;
      if (age > STALE_S) return { state: "idle" }; // soft watchdog on read
    }
    return b;
  } catch {
    return { state: "idle" };
  }
}

function parseValidate(id: number) {
  const raw = sGet(`validate:${id}`);
  if (!raw) return null;
  try { return JSON.parse(raw) as Record<string, unknown>; } catch { return null; }
}

export async function GET() {
  // Release a stale lock by writing back, so the UI is not "disabled" forever
  // even when the child process died (kill -9 / gateway restart).
  const raw = sGet("validate_busy");
  let busy = readBusy();
  if (raw && busy.state === "idle") sSet("validate_busy", JSON.stringify({ state: "idle" }));

  const rows = db.prepare(
    "SELECT id, name, tier, links_json, quest_type, updated_at FROM opportunities WHERE status='valid' ORDER BY updated_at",
  ).all() as Array<{ id: number; name: string; tier: string | null; links_json: string | null; quest_type: string | null; updated_at: string }>;

  const cards = rows.map((r) => ({ ...r, validate: parseValidate(r.id) }));
  busy = readBusy();
  return NextResponse.json({ ok: true, busy, cards, autopush: sGet("validate_autopush") === "1" });
}

export async function POST(req: Request) {
  const body = (await req.json().catch(() => ({}))) as { id?: number; action?: string; autopush?: string; rewrite?: boolean };
  const action = body.action ?? "";
  if (body.autopush !== undefined && !body.id) {
    sSet("validate_autopush", body.autopush === "1" ? "1" : "0");
    return NextResponse.json({ ok: true, autopush: body.autopush === "1" });
  }
  const id = Number(body.id);
  if (!id || !["run", "promote", "cancel", "build"].includes(action)) {
    return NextResponse.json({ error: "id + action (run|build|promote|cancel) required" }, { status: 400 });
  }
  const card = db.prepare("SELECT id,name,status FROM opportunities WHERE id=?").get(id) as
    | { id: number; name: string; status: string } | undefined;
  if (!card) return NextResponse.json({ error: "card not found" }, { status: 404 });

  if (action === "promote") {
    if (card.status !== "valid") return NextResponse.json({ error: "card is not in valid status" }, { status: 400 });
    const v = parseValidate(id) as { verdict?: string } | null;
    if (v?.verdict !== "ready") return NextResponse.json({ error: "not ready yet — run validation first" }, { status: 409 });
    db.prepare("UPDATE opportunities SET status='acc', updated_at=? WHERE id=? AND status='valid'")
      .run(new Date().toISOString(), id);
    return NextResponse.json({ ok: true, status: "acc" });
  }

  if (action === "cancel") {
    if (card.status !== "valid") return NextResponse.json({ error: "card is not in valid status" }, { status: 400 });
    db.prepare("UPDATE opportunities SET status='new', updated_at=? WHERE id=? AND status='valid'")
      .run(new Date().toISOString(), id);
    return NextResponse.json({ ok: true, status: "new" });
  }

  // action === "build" — run the LLM builder to CREATE a template.
  // Used on a no_template verdict: the deterministic validator cannot invent a
  // template, so the agent writes YAML and then calls the validator again.
  if (action === "build") {
    if (card.status !== "valid") return NextResponse.json({ error: "card is not in valid status" }, { status: 400 });
    if (!fs.existsSync(BUILDER)) return NextResponse.json({ error: `builder missing: ${BUILDER}` }, { status: 500 });
    db.prepare("BEGIN IMMEDIATE").run();
    try {
      const cur = readBusy();
      if (cur.state === "running") {
        db.prepare("ROLLBACK").run();
        return NextResponse.json({ error: `already running: ${cur.name ?? cur.id}`, busy: cur }, { status: 409 });
      }
      sSet("validate_busy", JSON.stringify({ state: "running", id, name: card.name, started_at: new Date().toISOString() }));
      db.prepare("COMMIT").run();
    } catch (e) {
      try { db.prepare("ROLLBACK").run(); } catch { /* done */ }
      return NextResponse.json({ error: `failed to take lock: ${(e as Error).message}` }, { status: 500 });
    }
    const logDir = path.join(ROOT, "data", "logs");
    fs.mkdirSync(logDir, { recursive: true });
    const logPath = path.join(logDir, `hat-build-${id}.log`);
    let pid: number | undefined;
    try {
      // `rewrite: true` → the builder backs up + deletes the old template (3 layers) then
      // rebuilds it with the runtime failure reason as context (item 4, 7 Dec).
      const extra = body.rewrite === true ? " --rewrite" : "";
      const child = spawn("/bin/bash", ["-lc", `exec "${PY}" "${BUILDER}" --id ${id}${extra} >> "${logPath}" 2>&1`], {
        detached: true,
        stdio: ["ignore", "ignore", "ignore"],
        cwd: ROOT,
        env: { ...process.env },
      });
      pid = child.pid;
      child.unref();
    } catch (e) {
      sSet("validate_busy", JSON.stringify({ state: "idle" }));
      return NextResponse.json({ error: `spawn builder failed: ${(e as Error).message}` }, { status: 500 });
    }
    const b = readBusy();
    sSet("validate_busy", JSON.stringify({ ...b, pid, log: logPath, mode: "build" }));
    return NextResponse.json({ ok: true, build: { id, name: card.name, pid, log: logPath } }, { status: 202 });
  }

  // action === "run" — GLOBAL single-flight (clicking one card disables the other buttons)
  if (card.status !== "valid") return NextResponse.json({ error: "card is not in valid status" }, { status: 400 });
  if (!fs.existsSync(SCRIPT)) return NextResponse.json({ error: `validator missing: ${SCRIPT}` }, { status: 500 });

  // Titik atomik: BEGIN IMMEDIATE mencegah dua tab menulis lock bersamaan.
  // A UI guard alone is not enough — two tabs can hit the button in the same millisecond.
  db.prepare("BEGIN IMMEDIATE").run();
  try {
    const cur = readBusy();
    if (cur.state === "running") {
      db.prepare("ROLLBACK").run();
      return NextResponse.json(
        { error: `already running: ${cur.name ?? cur.id}`, busy: cur },
        { status: 409 },
      );
    }
    const started = new Date().toISOString();
    sSet("validate_busy", JSON.stringify({ state: "running", id, name: card.name, started_at: started }));
    db.prepare("COMMIT").run();
  } catch (e) {
    try { db.prepare("ROLLBACK").run(); } catch { /* already rolled back */ }
    return NextResponse.json({ error: `failed to take lock: ${(e as Error).message}` }, { status: 500 });
  }

  const logDir = path.join(ROOT, "data", "logs");
  fs.mkdirSync(logDir, { recursive: true });
  const logPath = path.join(logDir, `hat-validate-${id}.log`);
  const fd = fs.openSync(logPath, "a");
  fs.writeSync(fd, `\n=== ${new Date().toISOString()} validating card ${id} (${card.name}) ===\n`);

  let pid: number | undefined;
  try {
    // setsid: the child process detaches from the request/service-tracker lifecycle.
    const child = spawn("/usr/bin/setsid", [PY, SCRIPT, "--id", String(id)], {
      detached: true, stdio: ["ignore", fd, fd], cwd: ROOT,
    });
    pid = child.pid;
    child.unref();
  } catch (e) {
    fs.closeSync(fd);
    sSet("validate_busy", JSON.stringify({ state: "idle" }));
    return NextResponse.json({ error: `spawn failed: ${(e as Error).message}` }, { status: 500 });
  }
  fs.closeSync(fd);

  const b = readBusy();
  sSet("validate_busy", JSON.stringify({ ...b, pid, log: logPath }));
  return NextResponse.json({ ok: true, run: { id, name: card.name, pid, log: logPath } }, { status: 202 });
}
