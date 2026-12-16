import { NextResponse } from "next/server";
import { execFile } from "child_process";
import { promisify } from "util";
import db from "@/lib/db";
import { AA_HOME, AA_BIN, AA_STATE_DB } from "@/lib/aaHome";

const execFileP = promisify(execFile);

// F2 — jalankan `aa radar scan` (on-demand) lalu sinkron hasil radar aa ke
// kartu opportunities source='radar' + jembatan aa_sync. Nol sekret di output.
export async function POST() {
  // 1) jalankan radar scan aa (identity Executor1 — id-default)
  let scan: { stored?: number; queued?: any[]; rejected?: number } | null = null;
  let scanErr: string | null = null;
  try {
    const { stdout, stderr } = await execFileP(AA_BIN, ["radar", "scan", "--identity", "id-default"], {
      timeout: 180000,
      env: { ...process.env, AIRDROP_HOME: AA_HOME },
    });
    try {
      const j = JSON.parse(stdout);
      scan = j.data ?? null;
      scanErr = stderr ? String(stderr).split("\n").filter(Boolean).length + " baris warn (stderr)" : null;
    } catch {
      scanErr = (stdout || stderr || "no stdout").toString().slice(0, 300);
    }
  } catch (e: any) {
    // coba parse stdout walau exit != 0 — radar sering exit 0 walau ada warn kanal
    let stdout = "";
    try { stdout = (e.stdout || "").toString(); } catch {}
    if (stdout) {
      try {
        const j = JSON.parse(stdout);
        scan = j.data ?? null;
      } catch { /* bukan JSON */ }
    }
    scanErr = (e.stderr || e.stdout || e.message || "radar gagal").toString().slice(0, 300);
  }
  if (!scan) {
    return NextResponse.json({ ok: false, error: scanErr ?? "radar gagal", phase: "scan" }, { status: 500 });
  }

  // 2) baca radar_items aa (read-only) — source of truth radar
  let radarItems: any[] = [];
  try {
    const db = new (await import("better-sqlite3").then((m) => m.default))(
      AA_STATE_DB,
      { readonly: true, fileMustExist: true },
    );
    try {
      radarItems = (db.prepare(
        "SELECT url, text, score, verdict, status FROM radar_items ORDER BY id DESC LIMIT 40",
      ).all() as any[]);
    } finally {
      db.close();
    }
  } catch (e: any) {
    return NextResponse.json({ ok: false, error: `baca radar_items: ${e.message}`, phase: "read", scan }, { status: 500 });
  }

  // 2.5) peta url → quest_id radar (aa quests; quest dibuat saat scan oleh
  // create_quest: id = `radar-<slug>-<hash6>`). aa_sync.aa_quest_id WAJIB
  // quest_id, BUKAN url — F5 sync (aa-sync-runs.py) mencocokkan run.quest_id.
  const urlToQuest: Map<string, string> = new Map();
  try {
    const db = new (await import("better-sqlite3").then((m) => m.default))(
      AA_STATE_DB,
      { readonly: true, fileMustExist: true },
    );
    try {
      const qs = (db.prepare("SELECT id, url FROM quests WHERE id LIKE 'radar-%'").all() as Array<{ id: string; url: string }>);
      for (const q of qs) if (q.url) urlToQuest.set(q.url, q.id);
    } finally {
      db.close();
    }
  } catch { /* nol quest radar belum → mapping kosong, aman */ }

  // 3) sinkron menjadi kartu opportunities source='radar' (dedup by url → aa_sync)
  // Parkir-ACC (P5, 7 Des): auto_autoapprove=ON (default, aman) → kartu auto parkir
  // status='new' (operator ACC dulu via 🚀 Auto → validasi). OFF → 'acc' langsung
  // (setelah AA dianggap aman). Ini satu-satunya jalur pembuat kartu auto → gerbang
  // parkir ditaruh DI SINI, konsisten dgn rancangan (alur #4: "parkir sampai di-ACC").
  let autoApprove = true;
  try {
    autoApprove = (db.prepare("SELECT value FROM settings WHERE key='auto_autoapprove'").get() as { value?: string } | undefined)?.value !== "0";
  } catch { /* absent = ON (aman) */ }
  let created = 0, skipped = 0, parked = 0;
  const now = new Date().toISOString();
  for (const it of radarItems) {
    if (!it.url) continue;
    // kunci jembatan = quest_id radar; fallback url kalau quest belum lahir
    const questId = urlToQuest.get(it.url) ?? it.url;
    // sudah pernah (aa_sync / opportunities) → skip
    const linked = db.prepare("SELECT opp_id FROM aa_sync WHERE aa_quest_id=?").get(questId) as
      | { opp_id: number }
      | undefined;
    if (linked) { skipped++; continue; }
    const same = db.prepare("SELECT 1 FROM opportunities WHERE links_json LIKE ? LIMIT 1").get(`%${it.url}%`);
    if (same) { skipped++; continue; }
    const name = (it.text || it.url).slice(0, 80).split("\n")[0].trim() || "Radar item";
    const status = autoApprove ? "new" : "acc"; // ON → parkir (menunggu ACC), OFF → langsung antrean
    const res = db.prepare(
      "INSERT INTO opportunities (tg_msg_id, chat, name, tier, links_json, body, quest_type, status, created_at, updated_at) " +
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
    ).run(null, "radar", name, it.score >= 70 ? "A" : it.score >= 55 ? "B" : "C",
      JSON.stringify([it.url]), (it.text || "").slice(0, 1000), "radar", status, now, now);
    db.prepare("INSERT OR IGNORE INTO aa_sync (aa_quest_id, opp_id, source, status, updated_at) VALUES (?,?,?,?,?)")
      .run(questId, Number(res.lastInsertRowid), "radar", "mapped", now);
    if (autoApprove) parked++; else created++;
  }

  return NextResponse.json({ ok: true, scan, radar_items: radarItems.length, created, parked, skipped });
}
