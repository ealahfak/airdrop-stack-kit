import db from "./db";
import { todayWIB, taskDone } from "./day";
import { sendTelegram, notifyConfigured } from "./notify";
import { execFile, spawn } from "child_process";
import { promisify } from "util";
import path from "path";

// Lightweight v2 bot commands (v1 /garapan /saran parity) — getUpdates polling,
// single-user: read-only, replies to TELEGRAM_CHAT_ID. Zero write actions via bot (K1).
const API = "https://api.telegram.org";

export function garapanText(): string {
  const projects = db.prepare("SELECT * FROM projects WHERE status='active' ORDER BY created_at DESC").all() as Array<Record<string, unknown>>;
  if (!projects.length) return "🎯 No jobs yet. Pick one from the Opportunities tab.";
  const today = todayWIB();
  const lines: string[] = ["🎯 <b>PENDING JOBS</b>", ""];
  let n = 0;
  const esc = (s: string) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  for (const p of projects) {
    const tasks = db.prepare(
      `SELECT t.*, (SELECT tl.auto FROM task_logs tl WHERE tl.task_id = t.id AND tl.day = ? LIMIT 1) AS auto_today
       FROM tasks t WHERE t.project_id=? ORDER BY t.id`,
    ).all(today, p.id) as Array<{ title: string; freq: string; last_done_date: string | null; auto_today: number | null }>;
    // auto_today (⚡ from the runner) MUST be counted too — /garapan only looked at
    // last_done_date, so a task whose cron already succeeded today still showed as pending
    // "pending" (10 tasks misreported on 30 Nov). One source: taskDone() in lib/day.
    const pending = tasks.filter((t) => !(taskDone(t.freq, t.last_done_date, today) || Boolean(t.auto_today)));
    if (pending.length) {
      n++;
      lines.push(`▸ <b>${esc(p.name as string)}</b> (${pending.length} nunggu)`);
      for (const t of pending.slice(0, 4)) lines.push(`  ☐ ${esc(t.title)}`);
    }
  }
  return n ? lines.join("\n") : "✅ Every job is done for today. Nice.";
}

function saranText(): string {
  const rows = db.prepare("SELECT name, tier, quest_type, links_json, created_at FROM opportunities WHERE status='new' ORDER BY created_at DESC LIMIT 5").all() as Array<Record<string, unknown>>;
  if (!rows.length) return "🛰️ No new cards yet. The radar keeps running.";
  return ["🛰️ <b>SARAN TERBARU</b>", ""]
    .concat(
      rows.map((o) => {
        let link = "";
        try {
          link = JSON.parse(String(o.links_json ?? "[]"))[0] ?? "";
        } catch { /* empty */ }
        const esc = (s: unknown) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
        return `▸ [${esc(o.tier)}] <b>${esc(o.name)}</b> (${esc(o.quest_type)})\n  ${esc(link)}`;
      }),
    )
    .join("\n");
}

const exec = promisify(execFile);
// The installer writes HAT_AA_* (setup.sh); the old AA_BIN/AA_CWD names are still honoured.
const AA_BIN = process.env.HAT_AA_BIN ?? process.env.AA_BIN ?? "aa";
const AA_CWD = process.env.HAT_AA_CWD ?? process.env.AA_CWD ?? process.cwd();
const AA_HOME = process.env.HAT_AA_HOME ?? "";

// Approval bridge: the gate code is sent to aa over Telegram ONLY, and the
// `approve <id> <KODE>` command is read HERE — the process that already holds
// long-poll token bot. Nol poller kedua = nol 409 Conflict.
export async function aa(args: string[]): Promise<{ ok: boolean; out: string }> {
  if (!AA_HOME) {
    return { ok: false, out: "agent is not configured (HAT_AA_HOME is empty) — run ./setup.sh" };
  }
  try {
    const { stdout } = await exec(AA_BIN, args, {
      cwd: AA_CWD,
      timeout: 60_000,
      env: { ...process.env, AIRDROP_HOME: AA_HOME },
    });
    return { ok: true, out: stdout.trim() };
  } catch (e: unknown) {
    const err = e as { stdout?: string; stderr?: string; message?: string };
    return { ok: false, out: (err.stdout || err.stderr || err.message || "").trim() };
  }
}

function aaVerdict(raw: string): string {
  try {
    const j = JSON.parse(raw) as { ok?: boolean; error?: string; data?: unknown };
    if (j.ok) return `✅ ${JSON.stringify(j.data)}`;
    return `❌ ${j.error ?? "failed"}`;
  } catch {
    return raw.slice(0, 300) || "(sunyi)";
  }
}

type Msg = { text?: string; chat?: { id?: number }; from?: { id?: number } } | undefined;

export const WRITE_CMD = /^\/?(aa\s+)?(gate\s+)?(approve|reject|stop|go)\b/i;

/** Routing decision for one update — pure, no I/O, so it can be tested. */
export function routeUpdate(msg: Msg, groupId: number, ownerId: number): { accept: boolean; text: string; write: boolean } {
  const text = msg?.text ?? "";
  const write = WRITE_CMD.test(text.trim());
  const base = { accept: false, text, write };
  if (!msg?.text) return base;
  const chatId = Number(msg.chat?.id ?? 0);
  const fromId = Number(msg.from?.id ?? 0);
  // Notification group (any member may read) or owner DM.
  if (chatId !== groupId && !(ownerId && chatId === ownerId)) return base;
  // Write commands come from the owner only — in a group anyone can type.
  if (write && (!ownerId || fromId !== ownerId)) return base;
  return { accept: true, text, write };
}

export async function gateCommand(text: string): Promise<string | null> {
  // Toleransi prefix: operator kadang mengetik `aa gate approve …` / `gate approve …`.
  // Old policy: revert silently (write=true → "write command not recognised"? No, this
  // runs in gateCommand). Normalisation: drop the `aa` bot prefix and the `gate` subcommand.
  let t = text.trim().replace(/^\//, "").replace(/^aa\s+/i, "");
  if (t.toLowerCase().startsWith("gate ")) t = t.slice(5).trimStart();
  const parts = t.split(/\s+/);
  const cmd = (parts[0] ?? "").toLowerCase();
  if (cmd === "approve" && parts.length === 3 && /^\d+$/.test(parts[1])) {
    const r = await aa(["gate", "approve", parts[1], parts[2]]);
    const verdict = aaVerdict(r.out);
    // approve→resume automation: once the gate is approved, cards with needs_operator
    // locked to that origin are ACC-ed immediately + hat-exec is triggered once (instead of waiting
    // for the 15m cron). Without this the operator "approves and nothing continues".
    let resumed = "";
    try {
      const g = JSON.parse(r.out)?.data;
      if (g?.gate && g.status === "approved") {
        const gg = await aa(["gate", "get", String(g.gate)]);
        const gd = JSON.parse(gg.out)?.data;
        const origin = gd?.payload?.origin ?? "";
        if (origin) {
          const rows = db.prepare(
            "SELECT id, name FROM opportunities WHERE status='needs_operator' " +
            "AND links_json LIKE ?",
          ).all(`%${origin}%`) as Array<{ id: number; name: string }>;
          for (const row of rows) {
            db.prepare("UPDATE opportunities SET status='acc', updated_at=datetime('now') WHERE id=?").run(row.id);
            resumed += `${row.name} `;
          }
          if (resumed) triggerHatExec();
        }
      }
    } catch { /* resume best-effort — balasan approve tetap utama */ }
    return `🔐 gate #${parts[1]}: ${verdict}${resumed ? `\n▶ Lanjut: ${resumed.trim()}` : ""}`;
  }
  if (cmd === "reject" && parts.length === 2 && /^\d+$/.test(parts[1])) {
    const r = await aa(["gate", "reject", parts[1]]);
    return `🚫 gate #${parts[1]}: ${aaVerdict(r.out)}`;
  }
  if (cmd === "stop" && parts.length === 1) {
    const r = await aa(["kill", "telegram stop"]);
    return `🛑 KILL ON — every aa execution stopped. ${aaVerdict(r.out)}`;
  }
  if (cmd === "go" && parts.length === 1) {
    const r = await aa(["unkill"]);
    return `🟢 KILL OFF — execution may run again. ${aaVerdict(r.out)}`;
  }
  return null;
}

const HELP = ["🤖 <b>COMMAND TRACKER</b>", "", "/garapan — jobs still pending today", "/saran — the 5 newest opportunity cards",
  "/help — this list", "", "<b>Executor</b>", "approve &lt;id&gt; &lt;KODE&gt; — setujui gate aa",
  "reject &lt;id&gt; — tolak gate", "stop / go — kill switch aa"].join("\n");

declare global {
  var __hat_bot_offset: number | undefined;
}

export async function handle(text: string): Promise<string | null> {
  const cmd = text.trim().split(/[\s@]/)[0].toLowerCase();
  if (cmd === "/garapan") return garapanText();
  if (cmd === "/saran") return saranText();
  if (cmd === "/help" || cmd === "/start") return HELP;
  return gateCommand(text);
}

/** Fire-and-forget: call hat-exec-gated.sh once in the background after a gate
 *  approve resumes a card. No waiting; duplication with the 15m cron is
 *  prevented by hat-exec's own DB lock (one process runs per tick). */
export function triggerHatExec(): void {
  // cwd = repo root; the "./scripts/hat-exec-gated.sh" script used to be run with
  // cwd "./scripts" ≈ scripts/scripts/… → ENOENT diam-diam (audit 16 Des, P0 #8).
  const sh = process.env.HAT_EXEC_SCRIPT ?? path.join(process.cwd(), "scripts", "hat-exec-gated.sh");
  const child = spawn("bash", [sh], { cwd: process.cwd(), detached: true, stdio: "ignore" });
  child.unref();
}

/** The offset MUST be persisted: restarting with offset 0 = Telegram replays the last
 *  24 hours of updates, and old `stop`/`approve` commands can be executed again. */
function loadOffset(): number {
  try {
    const row = db.prepare("SELECT value FROM settings WHERE key='botpoll_offset'").get() as { value?: string } | undefined;
    const n = Number(row?.value ?? 0);
    return Number.isFinite(n) && n > 0 ? n : 0;
  } catch {
    return 0;
  }
}

export function startBotPolling(): void {
  if (!notifyConfigured() || globalThis.__hat_bot_offset !== undefined) return;
  globalThis.__hat_bot_offset = loadOffset();
  console.log(
    `[bot] polling active (offset ${globalThis.__hat_bot_offset}) ` +
      `grup=${process.env.TELEGRAM_CHAT_ID ?? "-"} owner=${process.env.TELEGRAM_ALLOWED_ID ?? "-"} ` +
      `token=${(process.env.TELEGRAM_BOT_TOKEN ?? "").split(":")[0] || "-"}`,
  );
  const loop = async () => {
    while (globalThis.__hat_bot_offset !== undefined) {
      try {
        const r = await fetch(`${API}/bot${process.env.TELEGRAM_BOT_TOKEN}/getUpdates?timeout=50&offset=${globalThis.__hat_bot_offset}`, {
          signal: AbortSignal.timeout(60000),
        });
        const d = (await r.json()) as {
          ok?: boolean;
          error_code?: number;
          description?: string;
          result?: Array<{
            message?: { text?: string; chat?: { id?: number }; from?: { id?: number } };
            update_id: number;
          }>;
        };
        if (d.ok === false) {
          // Do not stay silent: a 409/401 here means the operator's commands are NOT being read.
          console.error(`[bot] getUpdates failed ${d.error_code}: ${d.description ?? ""}`);
          await new Promise((res) => setTimeout(res, d.error_code === 409 ? 30_000 : 10_000));
          continue;
        }
        const groupId = Number(process.env.TELEGRAM_CHAT_ID);
        const ownerId = Number(process.env.TELEGRAM_ALLOWED_ID ?? 0);
        for (const u of d.result ?? []) {
          globalThis.__hat_bot_offset = u.update_id + 1;
          const verdict = routeUpdate(u.message, groupId, ownerId);
          if (!verdict.accept) {
            // Diagnostics: rejected messages must be visible, otherwise we are blind.
            console.log(
              `[bot] tolak upd=${u.update_id} chat=${u.message?.chat?.id ?? "-"} from=${u.message?.from?.id ?? "-"} ` +
                `write=${verdict.write} text=${(verdict.text || "").slice(0, 40)}`,
            );
            continue;
          }
          console.log(
            `[bot] terima upd=${u.update_id} chat=${u.message?.chat?.id ?? "-"} from=${u.message?.from?.id ?? "-"} ` +
              `text=${(verdict.text || "").slice(0, 40)}`,
          );
          // try of its own: an error in a handler must NOT vanish silently (the outer
          // catch used to be empty → the offset advanced, the message vanished, no trace).
          try {
            const reply = await handle(verdict.text);
            if (reply) {
              // Gate/kill replies always go to the owner DM so codes & status do not leak into the group.
              const delivered = await sendTelegram(reply, verdict.write && ownerId ? ownerId : undefined);
              if (!delivered) console.error(`[bot] reply FAILED to send for upd=${u.update_id}`);
            } else if (verdict.write) {
              // Unrecognised write command: say so, do not stay silent.
              console.log(`[bot] unrecognised write command upd=${u.update_id}: ${verdict.text.slice(0, 60)}`);
              await sendTelegram(
                `⚠️ unrecognised command: <code>${verdict.text.slice(0, 80)}</code>\n` +
                  `Format: <code>approve &lt;id&gt; &lt;KODE&gt;</code> · <code>reject &lt;id&gt;</code> · <code>stop</code> · <code>go</code>`,
                verdict.write && ownerId ? ownerId : undefined,
              );
            } else {
              console.log(`[bot] no reply for upd=${u.update_id} (not a command)`);
            }
          } catch (e) {
            const msg = e instanceof Error ? `${e.name}: ${e.message}` : String(e);
            console.error(`[bot] handler ERROR upd=${u.update_id}: ${msg}`);
            await sendTelegram(`⚠️ command failed to process: ${msg.slice(0, 200)}`,
                               verdict.write && ownerId ? ownerId : undefined);
          }
        }
        // Liveness: a heartbeat proves this poller is really reading.
        try {
          const now = new Date().toISOString();
          db.prepare("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value")
            .run("job_ok:botpoll", now);
          db.prepare("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value")
            .run("botpoll_offset", String(globalThis.__hat_bot_offset ?? 0));
        } catch { /* DB sibuk — liveness berikutnya */ }
      } catch (e) {
        const msg = e instanceof Error ? `${e.name}: ${e.message}` : String(e);
        console.error(`[bot] loop error: ${msg}`);
        await new Promise((r) => setTimeout(r, 5000)); // jaringan — jeda pendek
      }
    }
  };
  void loop();
}
