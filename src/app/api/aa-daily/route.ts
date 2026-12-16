import { NextResponse } from "next/server";
import db from "@/lib/db";

// Tab AA Daily: kartu ber-ulang (proof_json.repeat.daily) + daftar task project-nya.
// Satu query kartu, satu query task per kartu — jumlah kartu harian kecil (satuan),
// jadi N+1 di sini lebih jelas dibaca daripada JOIN yang memecah baris task.
export async function GET() {
  const cards = db
    .prepare(
      `SELECT o.id, o.name, o.status, o.tier, o.quest_type, o.outcome, o.updated_at,
              COALESCE(json_extract(o.proof_json,'$.repeat.cooldown_h'), 24) AS cooldown_h,
              json_extract(o.proof_json,'$.repeat.daily_at') AS daily_at,
              json_extract(o.proof_json,'$.template') AS template,
              p.id AS project_id, p.name AS project_name,
              (SELECT MAX(r.ended_at) FROM exec_runs r
                WHERE r.card_id = o.id AND r.status = 'done') AS last_done
         FROM opportunities o
         LEFT JOIN projects p ON p.opp_id = o.id
        WHERE json_extract(o.proof_json,'$.repeat.daily') = 1
          AND o.status = 'acc'
        ORDER BY o.id`,
    )
    .all() as Array<Record<string, unknown>>;

  const now = Date.now();
  const out = cards.map((c) => {
    const tasks = c.project_id
      ? (db
          .prepare("SELECT id, title, freq, kind, last_done_date FROM tasks WHERE project_id = ? ORDER BY id")
          .all(c.project_id) as Array<Record<string, unknown>>)
      : [];
    const cd = Number(c.cooldown_h) || 0;
    // ended_at dua format: ISO ber-offset dan "YYYY-MM-DD HH:MM:SS" (UTC).
    const raw = c.last_done ? String(c.last_done) : "";
    const last = raw ? Date.parse(raw.includes("T") ? raw : raw.replace(" ", "T") + "Z") : 0;
    // daily_at = jam tetap WIB (bukan interval). Cutoff terakhir yang sudah lewat.
    let dueAt = last ? last + cd * 3600_000 : 0;
    const at = c.daily_at ? String(c.daily_at) : "";
    if (at) {
      const [hh, mm] = at.split(":").map(Number);
      const nowWib = new Date(now + 7 * 3600_000);
      const cut = new Date(nowWib);
      cut.setUTCHours(hh, mm, 0, 0);
      if (nowWib < cut) cut.setUTCDate(cut.getUTCDate() - 1);
      const cutUtc = cut.getTime() - 7 * 3600_000;
      dueAt = last && last >= cutUtc ? cutUtc + 86400_000 : 0;
    }
    return {
      ...c,
      tasks,
      due_in_h: dueAt && dueAt > now ? +((dueAt - now) / 3600_000).toFixed(1) : 0,
      due_at: dueAt ? new Date(dueAt).toISOString() : null,
    };
  });

  return NextResponse.json({ cards: out, server_time: new Date().toISOString() });
}
