import { NextResponse } from "next/server";
import db from "@/lib/db";
import { todayWIB, shiftWIBDay, taskDone } from "@/lib/day";

const todayUtc = () => todayWIB();

// Project type vocabulary — one source for validating `action: category` and the
// filter chips in the UI (the display list in page.tsx follows this).
const PROJECT_CATS = [
  "airdrop", "testnet", "mainnet", "quest", "node", "nft", "waitlist", "bounty", "social", "other",
];

// B2: a project counts as done when every manual task is complete, OR it is already
// done/archived with no manual tasks — "0/0 today" used to show as not done.
function statusDone(manual: Array<Record<string, unknown>>, p: Record<string, unknown>, doneCount: number) {
  if (manual.length > 0) return doneCount === manual.length;
  return String(p.status) === "done" || String(p.status) === "arsip";
}

// Jobs v2: manual projects (added by URL) + a daily task checklist.
export async function GET(req: Request) {
  const sp = new URL(req.url).searchParams;
  const bucket = sp.get("bucket");            // daily|once|phase|done|archive|all
  const statusParam = sp.get("status");       // legacy contract (bot /garapan, old links)
  // The bucket decides which statuses are fetched; the default stays status=active.
  const status =
    statusParam ??
    (bucket === "selesai" ? "done" : bucket === "arsip" ? "arsip" : bucket ? "active" : "active");
  const projects = (bucket === "all"
    ? db.prepare("SELECT * FROM projects WHERE status IN ('active','done','arsip') ORDER BY created_at DESC").all()
    : db.prepare("SELECT * FROM projects WHERE status = ? ORDER BY created_at DESC").all(status)) as Array<Record<string, unknown>>;
  const today = todayUtc();
  const out = projects.map((p) => {
    const tasks = db
      .prepare(
        `SELECT t.*, (SELECT tl.auto FROM task_logs tl WHERE tl.task_id = t.id AND tl.day = ? LIMIT 1) AS auto_today
         FROM tasks t WHERE t.project_id = ? ORDER BY t.id`,
      )
      .all(today, p.id) as Array<{ id: number; freq: string; last_done_date: string | null; auto_today: number | null; kind?: string } & Record<string, unknown>>;
    // list: manual tasks only — kind='cron' tasks moved to detail (Cron tab)
    const manual = tasks.filter((t) => (t.kind ?? "manual") === "manual");
    const doneCount = manual.filter((t) => taskDone(t.freq, t.last_done_date, today) || Boolean(t.auto_today)).length;
    // active days = distinct days in this project's task_logs (for the heatmap + streak)
    const days = (db.prepare(
      `SELECT DISTINCT tl.day FROM task_logs tl JOIN tasks t ON t.id = tl.task_id WHERE t.project_id = ?`,
    ).all(p.id) as Array<{ day: string }>).map((r) => r.day);
    const daySet = new Set(days);
    // streak = consecutive days; it may survive when today is not done yet (count from yesterday)
    let streak = 0;
    let cur = todayWIB();
    if (!daySet.has(cur)) cur = shiftWIBDay(cur, -1);
    while (daySet.has(cur)) {
      streak++;
      cur = shiftWIBDay(cur, -1);
    }
    // last cron error (card notice: fail = red until the next ok)
    // Ordering MUST use datetime(created_at) (run time), not id: sync can backfill
    // old runs after newer rows → ids are not chronological. Mixed formats (ISO+offset
    // from executions.db, 'YYYY-MM-DD HH:MM:SS' from the old sync) → normalise first.
    // Badge = the LAST run status per cron; one ok run after a failure clears it.
    const lastPerCron = db.prepare(
      `SELECT cron_name, status, detail FROM cron_events ce
       WHERE ce.project_id = ?
         AND ce.id = (SELECT id FROM cron_events x
                      WHERE x.project_id = ce.project_id AND x.cron_name = ce.cron_name
                      ORDER BY datetime(x.created_at) DESC, x.id DESC LIMIT 1)`,
    ).all(p.id) as Array<{ cron_name: string; status: string; detail: string | null }>;
    const failing = lastPerCron.filter((r) => r.status === "fail");
    const cronError = failing.length
      ? `${failing[0].cron_name}: ${failing[0].detail ?? "failed"}`
      : null;
    // One definition of "recurring": a cron task or freq daily/weekly (same as
    // close_project_if_one_shot). An explicit mode wins; without a mode = derived.
    const recurring = tasks.some((t) => (t.kind ?? "manual") === "cron" || ["daily", "weekly"].includes(String(t.freq)));
    const mode = String(p.mode ?? "");
    const b =
      p.status === "arsip" ? "arsip"
      : p.status === "done" ? "selesai"
      : mode === "staged" ? "fase"
      : mode === "daily" || (!mode && recurring) ? "harian"
      : "sekali";
    // complete = every manual task done, OR a done project with no manual tasks
    // (B2) — "0/0 today" was wrongly called not done while the project was finished.
    const all_done = statusDone(manual, p, doneCount);
    return {
      ...p,
      bucket: b,
      recurring,
      tasks: manual,
      cron_count: tasks.length - manual.length,
      cron_error: cronError,
      active_days: days,
      streak,
      done_ratio: manual.length ? `${doneCount}/${manual.length}` : (String(p.status) === "done" ? "selesai" : "0 task"),
      done_pct: manual.length ? Math.round((doneCount / manual.length) * 100) : 0,
      all_done,
    };
  });
  const filtered = !bucket || bucket === "all" ? out : out.filter((p) => p.bucket === bucket);
  // counts must be GLOBAL, not only from the fetched statuses — otherwise the
  // Done/Archive chips show zero while bucket=daily.
  const rows = db.prepare(`
    SELECT p.status, p.mode,
           EXISTS(SELECT 1 FROM tasks t WHERE t.project_id=p.id
                  AND (t.kind='cron' OR t.freq IN ('daily','weekly'))) AS rec
    FROM projects p`).all() as Array<{ status: string; mode: string | null; rec: number }>;
  const counts = rows.reduce<Record<string, number>>((a, r) => {
    const b = r.status === "arsip" ? "arsip" : r.status === "done" ? "selesai"
      : r.mode === "staged" ? "fase" : (r.mode === "daily" || (!r.mode && r.rec)) ? "harian" : "sekali";
    a[b] = (a[b] ?? 0) + 1;
    return a;
  }, {});
  return NextResponse.json({ projects: filtered, counts });
}

export async function POST(req: Request) {
  const body = (await req.json().catch(() => ({}))) as {
    action?: string; id?: number; url?: string; category?: string; name?: string;
    opp_id?: number; project_id?: number; title?: string; freq?: string; link?: string; chain?: string; text?: string;
  };
  const now = new Date().toISOString();

  // --- project actions ---
  if (body.action) {
    if (!body.id) return NextResponse.json({ error: "id required" }, { status: 400 });
    if (body.action === "delete") {
      // F2-A2: deleting a project must NOT leave a card stuck in 'garap'
      // (a hole the first fix missed: delete only removed the project + tasks).
      // The card goes back to Opportunities (status='new') so it can be worked again
      // or skipped; cards already done are not resurrected.
      const proj = db.prepare("SELECT id, opp_id, workspace FROM projects WHERE id=?").get(body.id) as
        | { id: number; opp_id: number | null; workspace: string | null }
        | undefined;
      if (!proj) return NextResponse.json({ error: "project nggak ada" }, { status: 404 });
      const { removeWorkspaceDir } = await import("@/lib/workspace");
      const rm = removeWorkspaceDir(proj.workspace, proj.id);
      db.prepare("DELETE FROM tasks WHERE project_id = ?").run(proj.id);
      db.prepare("DELETE FROM projects WHERE id = ?").run(proj.id);
      if (proj.opp_id) {
        db.prepare(
          "UPDATE opportunities SET status='new', outcome=NULL, reward=NULL, proof_json=NULL, updated_at=? WHERE id=? AND status IN ('garap','acc')",
        ).run(now, proj.opp_id);
      }
      return NextResponse.json({ ok: true, workspace_deleted: rm.ok, workspace_error: rm.error ?? null });
    } else if (body.action === "unGarap") {
      // cancel a job: project + tasks + workspace folder are deleted COMPLETELY (operator ACC
      // 26 Nov), the opportunity card returns to status='new' and opp_id is cleared.
      const proj = db.prepare("SELECT id, opp_id, workspace, name FROM projects WHERE id=?").get(body.id) as
        | { id: number; opp_id: number | null; workspace: string | null; name: string }
        | undefined;
      if (!proj) return NextResponse.json({ error: "project nggak ada" }, { status: 404 });
      const { removeWorkspaceDir } = await import("@/lib/workspace");
      const rm = removeWorkspaceDir(proj.workspace, proj.id);
      db.prepare("DELETE FROM tasks WHERE project_id = ?").run(proj.id);
      db.prepare("DELETE FROM projects WHERE id = ?").run(proj.id);
      if (proj.opp_id) {
        // Guard IN ('garap','acc'): executor-created cards are still 'acc' when
        // cancelled — only 'garap' used to be reset, so an 'acc' card stayed
        // in the queue while its project was already deleted (exec re-ran it).
        db.prepare("UPDATE opportunities SET status='new', outcome=NULL, reward=NULL, proof_json=NULL, updated_at=? WHERE id=? AND status IN ('garap','acc')").run(now, proj.opp_id);
      }
      return NextResponse.json({ ok: true, workspace_deleted: rm.ok, workspace_error: rm.error ?? null });
    } else if (["arsip", "restore", "done"].includes(body.action)) {
      const st = body.action === "restore" ? "active" : body.action;
      db.prepare("UPDATE projects SET status=?, updated_at=? WHERE id=?").run(st, now, body.id);
      // F2-A: finishing a project also closes its job card. Cards used to stick
      // at status='garap' forever: absent from Opportunities (GET only status=new),
      // absent from Jobs (that tab lists projects), and the digest nagged
      // "fill in the outcome in the UI" when no such UI existed. Outcome = project notes
      // (the [..] marker prefix stripped), falling back to the project name.
      // Guard status IN ('garap','acc'): 'garap' = the manual path; 'acc' = a card
      // created by the executor (hat-exec takes from acc, sets done after the run)
      // — if a project is closed by hand before the run happened, the card must leave
      // the queue, not be executed again. Cards ALREADY done are not overwritten.
      if (body.action === "done") {
        const proj = db.prepare("SELECT opp_id, notes, name FROM projects WHERE id=?").get(body.id) as
          | { opp_id: number | null; notes: string | null; name: string }
          | undefined;
        if (proj?.opp_id) {
          const outcome =
            (proj.notes ?? "").replace(/^\[[^\]]*\]\s*/, "").trim().slice(0, 500) ||
            `project finished: ${proj.name}`;
          db.prepare(
            "UPDATE opportunities SET status='done', outcome=?, reward=COALESCE(reward,''), proof_json=?, updated_at=? WHERE id=? AND status IN ('garap','acc')",
          ).run(outcome, JSON.stringify({ via: "project", project_id: body.id, at: now }), now, proj.opp_id);
        }
      }
    } else if (body.action === "phase") {
      // Phase position for staged projects (mode=staged). Free text, truncated to 200 chars.
      db.prepare("UPDATE projects SET phase=?, updated_at=? WHERE id=?").run(String(body.text ?? "").slice(0, 200), now, body.id);
    } else if (body.action === "reff") {
      db.prepare("UPDATE projects SET reff=?, updated_at=? WHERE id=?").run(String(body.url ?? "").slice(0, 300), now, body.id);
    } else if (body.action === "category") {
      // Card type can be changed from the UI (e.g. to `airdrop`) — the vocabulary is limited
      // to the same list as the filter, not free text.
      const cat = String(body.text ?? "").trim();
      if (!PROJECT_CATS.includes(cat)) {
        return NextResponse.json({ error: `jenis nggak dikenal: ${cat}` }, { status: 400 });
      }
      db.prepare("UPDATE projects SET category=?, updated_at=? WHERE id=?").run(cat, now, body.id);
    } else if (body.action === "notes") {
      db.prepare("UPDATE projects SET notes=?, updated_at=? WHERE id=?").run(String(body.text ?? "").slice(0, 8000), now, body.id);
    } else {
      return NextResponse.json({ error: "action nggak dikenal" }, { status: 400 });
    }
    return NextResponse.json({ ok: true });
  }

  // --- add project (by URL) ---
  if (body.url) {
    let name = (body.name ?? "").trim();
    if (!name) {
      try {
        name = (new URL(body.url).hostname.replace(/^www\.|^app\.|^portal\./i, "").split(".").slice(-2, -1)[0] ?? "?")
          .replace(/[-_]+/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
      } catch {
        return NextResponse.json({ error: "URL nggak valid" }, { status: 400 });
      }
    }
    const r = db.prepare(
      "INSERT INTO projects (opp_id, name, url, category, created_at, updated_at) VALUES (?,?,?,?,?,?)",
    ).run(body.opp_id ?? null, name.slice(0, 80), body.url.slice(0, 300), body.category ?? "other", now, now);
    const newId = Number(r.lastInsertRowid);
    // workspace folder = ./workspace/<slug> (pola "new project" operator)
    try {
      const { createWorkspace } = await import("@/lib/workspace");
      createWorkspace(newId, name);
    } catch (e) {
      console.error("[workspace] failed to create folder:", (e as Error).message); // the project is still created, the folder follows manually
    }
    return NextResponse.json({ ok: true, id: newId });
  }

  // --- add task (a URL in the title becomes a link automatically — same on every path) ---
  if (body.project_id && body.title?.trim()) {
    if (db.prepare("SELECT status FROM projects WHERE id=?").get(body.project_id) === undefined) {
      return NextResponse.json({ error: "project nggak ada" }, { status: 404 });
    }
    let title = body.title.trim().slice(0, 200);
    let link = body.link ?? null;
    if (!link) {
      const m = title.match(/(https?:\/\/\S+)/);
      if (m) {
        link = m[1].replace(/[.,)]+$/, "").slice(0, 300);
        title = (title.replace(m[1], "").trim() || link.slice(0, 60)).slice(0, 120);
      }
    } else link = link.slice(0, 300);
    const r = db.prepare(
      "INSERT INTO tasks (project_id, title, freq, link, chain, created_at) VALUES (?,?,?,?,?,?)",
    ).run(body.project_id, title, body.freq === "once" || body.freq === "weekly" ? body.freq : "daily", link, body.chain ?? null, now);
    return NextResponse.json({ ok: true, id: r.lastInsertRowid });
  }

  return NextResponse.json({ error: "url / project_id+title required" }, { status: 400 });
}
