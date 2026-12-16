import { NextResponse } from "next/server";
import db from "@/lib/db";
import { todayWIB, shiftWIBDay, taskDone } from "@/lib/day";
import { projectEvidence } from "@/lib/evidence";

// B2: project dianggap beres kalau semua task selesai ATAU berstatus done/arsip
// tanpa task — dulu "0/0 hari ini" tampil sebagai belum beres.
function statusDone(tasks: Array<Record<string, unknown>>, p: Record<string, unknown>, doneCount: number) {
  if (tasks.length > 0) return doneCount === tasks.length;
  return String(p.status) === "done" || String(p.status) === "arsip";
}

// Detail satu project (kartu garapan) — dipakai /project?id=.
// Opsi D: + active_days (heatmap) + streak + enrichment udah ikut di ...p.
export async function GET(req: Request) {
  const id = Number(new URL(req.url).searchParams.get("id") ?? 0);
  const p = db.prepare("SELECT * FROM projects WHERE id=?").get(id) as Record<string, unknown> | undefined;
  if (!p) return NextResponse.json({ error: "nggak ada" }, { status: 404 });
  const today = todayWIB();
  const tasksRaw = db.prepare(
    `SELECT t.*, (SELECT tl.auto FROM task_logs tl WHERE tl.task_id = t.id AND tl.day = ? LIMIT 1) AS auto_today
     FROM tasks t WHERE t.project_id=? ORDER BY id`,
  ).all(today, id) as Array<{ id: number; freq: string; last_done_date: string | null; auto_today: number | null } & Record<string, unknown>>;
  const doneCount = tasksRaw.filter((t) => taskDone(t.freq, t.last_done_date, today) || Boolean(t.auto_today)).length;
  // hari aktif + streak (pola route list)
  const days = (db.prepare(
    `SELECT DISTINCT tl.day FROM task_logs tl JOIN tasks t ON t.id = tl.task_id WHERE t.project_id = ?`,
  ).all(id) as Array<{ day: string }>).map((r) => r.day);
  const daySet = new Set(days);
  let streak = 0;
  let cur = todayWIB();
  if (!daySet.has(cur)) cur = shiftWIBDay(cur, -1);
  while (daySet.has(cur)) {
    streak++;
    cur = shiftWIBDay(cur, -1);
  }
  // Bucket sama dengan route list (satu definisi "berulang") — dipakai chip label
  // di tab detail supaya tidak menghitung ulang dengan rumus berbeda.
  const recurring = tasksRaw.some((t) => (t.kind ?? "manual") === "cron" || ["daily", "weekly"].includes(String(t.freq)));
  const mode = String(p.mode ?? "");
  const bucket =
    p.status === "arsip" ? "arsip"
    : p.status === "done" ? "selesai"
    : mode === "staged" ? "fase"
    : mode === "daily" || (!mode && recurring) ? "harian"
    : "sekali";
  return NextResponse.json({
    project: {
      ...p,
      bucket,
      tasks: tasksRaw,
      active_days: days,
      streak,
      done_ratio: tasksRaw.length ? `${doneCount}/${tasksRaw.length}` : (String(p.status) === "done" ? "selesai" : "0 task"),
      done_pct: tasksRaw.length ? Math.round((doneCount / tasksRaw.length) * 100) : 0,
      all_done: statusDone(tasksRaw, p, doneCount),
    },
    // quest rotasi — riwayat MENUMPUK (nol auto-delete), terbaru dulu
    quest_sets: (db.prepare(
      "SELECT day, quests_json, source, fetched_at FROM daily_quest_sets WHERE project_id = ? ORDER BY day DESC",
    ).all(id) as Array<{ day: string; quests_json: string; source: string | null; fetched_at: string }>).map((r) => {
      try { return { ...r, quests: JSON.parse(r.quests_json) as Array<Record<string, unknown>> }; }
      catch { return { ...r, quests: [] }; }
    }),
    // cron lane — task kind='cron' + event log (tab Cron di detail)
    cron_tasks: (db.prepare(
      `SELECT t.*, (SELECT tl.auto FROM task_logs tl WHERE tl.task_id = t.id AND tl.day = ? LIMIT 1) AS auto_today
       FROM tasks t WHERE t.project_id = ? AND t.kind = 'cron' ORDER BY t.id`,
    ).all(today, id) as Array<Record<string, unknown>>),
    cron_events: (db.prepare(
      "SELECT cron_name, day, status, detail, created_at FROM cron_events WHERE project_id = ? ORDER BY datetime(created_at) DESC, id DESC LIMIT 30",
    ).all(id) as Array<Record<string, unknown>>),
    // Jejak "apa yang dipakai/diisi" — wallet, akun sosial, langkah run, bukti.
    evidence: projectEvidence(Number(p.opp_id) || null),
  });
}
