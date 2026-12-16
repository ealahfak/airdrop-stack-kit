import { NextResponse } from "next/server";
import db from "@/lib/db";
import { pollChats } from "@/lib/tgUser";
import { screenMessage, lastGate, sameProject, primaryFirst, type BuzzInput } from "@/lib/screen";
import { sendTelegram, cardMessage } from "@/lib/notify";

// Jalur poll utama F1 (Bearer cron): archive whitelist → screening heuristik →
// Opportunities cards (name-containment dedup) → TG notification for tier S/A.
export async function POST() {
  const monitored = db.prepare("SELECT COUNT(*) n FROM settings WHERE key LIKE 'monitored_chat:%'").get() as { n: number };
  const result = await pollChats();
  const alerts: string[] = [];
  if (result.sessionLost) alerts.push("Sesi userbot hilang — re-login perlu");
  if (result.error) alerts.push(result.error);

  // archive for buzz: messages from the last 7 days (retention trims the rest) — cutoff
  // ISO dihitung di JS; messages.date = ISO 'T' format, datetime('now') space-format beda
  const archive = db
    .prepare("SELECT text, chat, reactions, replies FROM messages WHERE date > ?")
    .all(new Date(Date.now() - 7 * 24 * 60 * 60 * 1000).toISOString()) as BuzzInput[];

  let cards = 0, notifs = 0, notifFailed = 0;
  // P3 (9 Dec): reject trail. A rejected message does NOT disappear without a record —
  // the gate, the text and the rescued flag are stored so it can be audited & counted.
  const rejects: Array<{ chat: string; msg_id: number; text: string; urls: string[]; gate: string; date: Date }> = [];
  const markReject = (m: { chat: string; id: number; text: string; urls?: string[]; date?: Date }, gate: string) => {
    db.prepare(
      "INSERT INTO screen_rejects (chat, msg_id, gate, text, at) VALUES (?,?,?,?,?) " +
        "ON CONFLICT(chat, msg_id) DO UPDATE SET gate=excluded.gate, text=excluded.text, at=excluded.at",
    ).run(m.chat, m.id, gate || "unknown", (m.text ?? "").slice(0, 2000), new Date().toISOString());
    rejects.push({ chat: m.chat, msg_id: m.id, text: m.text ?? "", urls: m.urls ?? [], gate: gate || "unknown", date: m.date ?? new Date() });
  };
  // A5/F2: anti double-scan — when driver=radar, poll must NOT screen chats that
  // already feed radar aa (radar_sources.yaml). Radar & poll = two lenses;
  // one chat must not be born twice from two drivers.
  let radarChats: Set<string> | null = null;
  const driverRow = db.prepare("SELECT value FROM settings WHERE key='driver'").get() as { value?: string } | undefined;
  if (driverRow?.value === "radar") {
    try {
      const fs = await import("fs");
      const path = await import("path");
      const { AA_HOME } = await import("@/lib/aaHome");
      const ry = path.join(AA_HOME, "radar_sources.yaml");
      if (fs.existsSync(ry)) {
        const src = fs.readFileSync(ry, "utf8");
        radarChats = new Set<string>();
        const m = src.matchAll(/tg_channels:[\s\S]*?(?=^\S|\Z)/gm);
        for (const mm of m) {
          for (const row of mm[0].split("\n")) {
            const u = row.match(/(?:channels?|url|user(?:name)?|handle|source):\s*["']?(@?[\w.]+)["']?/i);
            if (u) radarChats.add(String(u[1]).replace(/^@/, "").toLowerCase());
            const u2 = row.match(/@([\w.]+)/);
            if (u2) radarChats.add(u2[1].toLowerCase());
          }
        }
      }
    } catch { /* file access failed → radarChats stays null = do not skip (safe) */ }
  }
  for (const m of result.messages) {
    // A5: skip chats that feed the radar (only when driver=radar)
    if (radarChats && m.chat && radarChats.has(String(m.chat).replace(/^@/, "").toLowerCase() ?? "")) continue;
    const v = screenMessage(m.text, archive, m.urls);
    if (!v) { markReject(m, lastGate()); continue; }
    // dedup layer 1 — tg_msg_id: ONE Telegram message = ONE card. This key
    // cannot change; names & links can (rename/rescore), so dedup
    // based on names alone once let 3 cards out of one message (95828).
    const sameMsg = db.prepare("SELECT 1 FROM opportunities WHERE tg_msg_id = ? LIMIT 1").get(m.id);
    if (sameMsg) continue;
    // dedup layer 2 — name containment OR same project host (the v1 lesson:
    // S6 grouping). AUDIT F1 30 Nov: names only before → 16 hosts had >1 card
    // (ATLAS vs Globemarkets, TRAC/TNK/TAP di faucet.trac.network).
    const existing = db.prepare("SELECT id, name, links_json FROM opportunities").all() as Array<{
      id: number; name: string; links_json: string | null;
    }>;
    if (existing.some((o) => {
      let links: string[] = [];
      try { links = JSON.parse(o.links_json ?? "[]"); } catch { /* rusak */ }
      return sameProject({ name: o.name, links }, { name: v.name, links: v.links });
    })) continue;
    db.prepare(
      "INSERT INTO opportunities (tg_msg_id, chat, name, tier, links_json, body, quest_type, status, created_at, updated_at) " +
        "VALUES (?,?,?,?,?,?,?,'new',?,?)",
    ).run(m.id, m.chat, v.name, v.tier, JSON.stringify(primaryFirst(v.link, v.links)), m.text, v.quest_type, new Date().toISOString(), new Date().toISOString());
    cards++;
    if (v.tier === "S" || v.tier === "A") {
      // AUDIT F1: the `&&` used to short-circuit — when sendTelegram returned false the notification
      // vanished WITHOUT a trace (no alert, no log). Now it is counted & reported.
      if (await sendTelegram(cardMessage({ ...v, body: m.text, chat: m.chat }))) notifs++;
      else notifFailed++;
    }
  }
  // P2 (9 Dec): the LLM rescue layer — only for messages that JUST failed in
  // this cycle (max 25). The gate still decides; the LLM only takes a second look.
  let rescued = 0, llmCalls = 0;
  const llmOn = (db.prepare("SELECT value FROM settings WHERE key='llm_func_screen'").get() as { value?: string } | undefined)?.value;
  // Only messages <=14 days old: a "rescue" for opportunities still worth working,
  // not archaeology of dead airdrops that would only produce stale cards.
  const fresh = rejects.filter((r) => r.date.getTime() > Date.now() - 14 * 24 * 60 * 60 * 1000);
  if (llmOn === "1" && fresh.length) {
    try {
      const out = await llmRescue(fresh.slice(0, 25), archive);
      rescued = out.rescued; llmCalls = out.calls;
      if (rescued) {
        // rescued cards are still counted & notified just like the normal path
        for (const r of out.carded) { cards++; if (r.notified) notifs++; else if (r.tier === "S" || r.tier === "A") notifFailed++; }
      }
    } catch (e) {
      alerts.push(`llm rescue failed: ${(e as Error).message.slice(0, 80)}`);
    }
  }
  if (notifFailed) alerts.push(`S/A notification failed to send: ${notifFailed}`);

  // P1-7: job_ok ONLY when the poll is genuinely healthy. Lost session / error =
  // do not claim alive — the heartbeat & digest read this key.
  const healthy = !result.sessionLost && !result.error;
  if (healthy) {
    db.prepare(
      "INSERT INTO settings (key, value) VALUES ('job_ok:poll', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
    ).run(new Date().toISOString());
  } else {
    db.prepare(
      "INSERT INTO settings (key, value) VALUES ('job_fail:poll', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
    ).run(new Date().toISOString());
  }
  if (alerts.length) {
    db.prepare("INSERT INTO alerts (kind, level, message, created_at) VALUES ('poll','warn',?,?)").run(
      alerts.join(" | "), new Date().toISOString(),
    );
  }
  return NextResponse.json({
    ok: healthy,
    degraded: !healthy,
    monitored: monitored.n,
    scanned: result.messages.length,
    newMessages: result.newCount,
    cards,
    notifs,
    rejects: rejects.length,
    rejectsByGate: rejects.reduce<Record<string, number>>((a, r) => { a[r.gate] = (a[r.gate] ?? 0) + 1; return a; }, {}),
    llmCalls,
    rescued,
    alerts,
  });
}

type RejectCand = { chat: string; msg_id: number; text: string; urls: string[]; gate: string };

/** Run scripts/hat-screen-llm.py for messages that failed the gate. Child process
 *  dead/timeout = zero rescue (the poll still succeeds). Links from the LLM are limited to URLs
 *  actually present in the text/entities — zero fantasy links. */
async function llmRescue(cands: RejectCand[], archive: BuzzInput[]) {
  const { spawn } = await import("child_process");
  const path = await import("path");
  const cwd = process.cwd();
  const payload = JSON.stringify({ items: cands.map((c) => ({ chat: c.chat, msg_id: c.msg_id, text: c.text, urls: c.urls })) });
  const raw = await new Promise<string>((resolve, reject) => {
    const py = spawn("python3", [path.join(cwd, "scripts", "hat-screen-llm.py")], { cwd });
    let out = "", err = "";
    const t = setTimeout(() => { py.kill("SIGKILL"); reject(new Error("timeout 150s")); }, 150_000);
    py.stdout.on("data", (b) => { out += b.toString(); });
    py.stderr.on("data", (b) => { err += b.toString(); });
    py.on("close", (code) => { clearTimeout(t); code === 0 ? resolve(out) : reject(new Error(err.trim().slice(0, 200) || `exit ${code}`)); });
    py.stdin.write(payload); py.stdin.end();
  });
  const parsed = JSON.parse(raw.trim() || "{}");
  const results: Array<{ chat: string; msg_id: number; opportunity: boolean; tier: string; name: string; link: string; quest_type: string; reason: string }> = parsed.results ?? [];
  const existing = db.prepare("SELECT id, name, links_json FROM opportunities").all() as Array<{ id: number; name: string; links_json: string | null }>;
  const carded: Array<{ tier: string; notified: boolean }> = [];
  for (const r of results) {
    if (!r.opportunity || !r.name) continue;
    const src = cands.find((c) => c.chat === r.chat && c.msg_id === r.msg_id);
    if (!src) continue;
    const links = [r.link, ...src.urls].filter((u) => typeof u === "string" && /^https?:\/\//i.test(u));
    const linksU = [...new Set(links)];
    const v = { name: r.name.slice(0, 80), link: linksU[0] ?? "", links: linksU, tier: (["S", "A", "B", "C"].includes(r.tier) ? r.tier : "B") as "S" | "A" | "B" | "C", quest_type: r.quest_type || "other" };
    if (db.prepare("SELECT 1 FROM opportunities WHERE tg_msg_id = ? LIMIT 1").get(r.msg_id)) continue;
    if (existing.some((o) => {
      let ol: string[] = [];
      try { ol = JSON.parse(o.links_json ?? "[]"); } catch { /* rusak */ }
      return sameProject({ name: o.name, links: ol }, { name: v.name, links: v.links });
    })) continue;
    db.prepare(
      "INSERT INTO opportunities (tg_msg_id, chat, name, tier, links_json, body, quest_type, status, created_at, updated_at) " +
        "VALUES (?,?,?,?,?,?,?,'new',?,?)",
    ).run(r.msg_id, r.chat, v.name, v.tier, JSON.stringify(primaryFirst(v.link, v.links)), src.text, v.quest_type, new Date().toISOString(), new Date().toISOString());
    db.prepare("UPDATE screen_rejects SET rescued=1 WHERE chat=? AND msg_id=?").run(r.chat, r.msg_id);
    let notified = false;
    if (v.tier === "S" || v.tier === "A") notified = await sendTelegram(cardMessage({ ...v, body: src.text, chat: r.chat }));
    void archive;
    carded.push({ tier: v.tier, notified });
  }
  return { calls: Number(parsed.calls ?? 0), rescued: carded.length, carded };
}
