import { NextResponse } from "next/server";
import db from "@/lib/db";
import { todayWIB, shiftWIBDay, taskDone } from "@/lib/day";

const todayUtc = () => todayWIB();

// Kosakata jenis project — satu sumber untuk validasi `action: category` dan
// chip filter di UI (daftar tampilan di page.tsx mengikuti ini).
const PROJECT_CATS = [
  "airdrop", "testnet", "mainnet", "quest", "node", "nft", "waitlist", "bounty", "social", "other",
];

// B2: project dianggap beres kalau semua task manual selesai, ATAU sudah berstatus
// done/arsip tanpa task manual — dulu "0/0 hari ini" tampil sebagai belum beres.
function statusDone(manual: Array<Record<string, unknown>>, p: Record<string, unknown>, doneCount: number) {
  if (manual.length > 0) return doneCount === manual.length;
  return String(p.status) === "done" || String(p.status) === "arsip";
}

// Garapan v2: project manual (tambah by URL) + checklist task harian.
export async function GET(req: Request) {
  const sp = new URL(req.url).searchParams;
  const bucket = sp.get("bucket");            // harian|sekali|fase|selesai|arsip|all
  const statusParam = sp.get("status");       // kontrak lama (bot /garapan, link lama)
  // Bucket menentukan status yang diambil; default tetap status=active.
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
    // list: task manual doang — task kind='cron' pindah ke detail (tab Cron)
    const manual = tasks.filter((t) => (t.kind ?? "manual") === "manual");
    const doneCount = manual.filter((t) => taskDone(t.freq, t.last_done_date, today) || Boolean(t.auto_today)).length;
    // hari aktif = distinct day di task_logs project ini (buat heatmap + streak)
    const days = (db.prepare(
      `SELECT DISTINCT tl.day FROM task_logs tl JOIN tasks t ON t.id = tl.task_id WHERE t.project_id = ?`,
    ).all(p.id) as Array<{ day: string }>).map((r) => r.day);
    const daySet = new Set(days);
    // streak = hari beruntun; boleh selamat kalau hari ini belum (hitung dari kemarin)
    let streak = 0;
    let cur = todayWIB();
    if (!daySet.has(cur)) cur = shiftWIBDay(cur, -1);
    while (daySet.has(cur)) {
      streak++;
      cur = shiftWIBDay(cur, -1);
    }
    // cron error terakhir (notif di kartu: fail = merah sampai ok berikutnya)
    // Urutan WAJIB datetime(created_at) (waktu run), bukan id: sync bisa mem-backfill
    // run lama setelah baris baru → id tidak kronologis. Format campur (ISO+offset
    // dari executions.db, 'YYYY-MM-DD HH:MM:SS' dari sync lama) → normalisasi dulu.
    // Badge = status run TERAKHIR per cron; satu run ok setelah fail = padam.
    const lastPerCron = db.prepare(
      `SELECT cron_name, status, detail FROM cron_events ce
       WHERE ce.project_id = ?
         AND ce.id = (SELECT id FROM cron_events x
                      WHERE x.project_id = ce.project_id AND x.cron_name = ce.cron_name
                      ORDER BY datetime(x.created_at) DESC, x.id DESC LIMIT 1)`,
    ).all(p.id) as Array<{ cron_name: string; status: string; detail: string | null }>;
    const failing = lastPerCron.filter((r) => r.status === "fail");
    const cronError = failing.length
      ? `${failing[0].cron_name}: ${failing[0].detail ?? "gagal"}`
      : null;
    // Satu definisi "berulang": task cron atau freq daily/weekly (sama dengan
    // close_project_if_one_shot). mode eksplisit menang; tanpa mode = turunan.
    const recurring = tasks.some((t) => (t.kind ?? "manual") === "cron" || ["daily", "weekly"].includes(String(t.freq)));
    const mode = String(p.mode ?? "");
    const b =
      p.status === "arsip" ? "arsip"
      : p.status === "done" ? "selesai"
      : mode === "staged" ? "fase"
      : mode === "daily" || (!mode && recurring) ? "harian"
      : "sekali";
    // sempurna = semua task manual selesai, ATAU project done tanpa task manual
    // (B2) — "0/0 hari ini" dulu keliru disebut belum beres padahal project selesai.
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
  // counts harus GLOBAL, bukan hanya dari status yang diambil — kalau tidak, chip
  // Selesai/Arsip menampilkan angka kosong saat bucket=harian.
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
    if (!body.id) return NextResponse.json({ error: "id wajib" }, { status: 400 });
    if (body.action === "delete") {
      // F2-A2: hapus project TIDAK boleh meninggalkan kartu nyangkut 'garap'
      // (lubang yang lolos dari fix pertama: delete cuma hapus project+tasks).
      // Kartu dikembalikan ke Peluang (status='new') supaya bisa di-garap ulang
      // atau di-skip; kartu yang sudah done tidak dibangkitkan.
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
      // batalkan garapan: project + tasks + folder workspace dihapus TOTAL (ACC operator
      // 26 Nov), kartu opportunity balik status='new' + opp_id dilepas.
      const proj = db.prepare("SELECT id, opp_id, workspace, name FROM projects WHERE id=?").get(body.id) as
        | { id: number; opp_id: number | null; workspace: string | null; name: string }
        | undefined;
      if (!proj) return NextResponse.json({ error: "project nggak ada" }, { status: 404 });
      const { removeWorkspaceDir } = await import("@/lib/workspace");
      const rm = removeWorkspaceDir(proj.workspace, proj.id);
      db.prepare("DELETE FROM tasks WHERE project_id = ?").run(proj.id);
      db.prepare("DELETE FROM projects WHERE id = ?").run(proj.id);
      if (proj.opp_id) {
        // Guard IN ('garap','acc'): kartu yang dibuat executor masih 'acc' saat
        // dibatalkan — dulu cuma 'garap' yang direset, jadi kartu 'acc' tetap
        // di antrean padahal project-nya sudah dihapus (exec jalan ulang).
        db.prepare("UPDATE opportunities SET status='new', outcome=NULL, reward=NULL, proof_json=NULL, updated_at=? WHERE id=? AND status IN ('garap','acc')").run(now, proj.opp_id);
      }
      return NextResponse.json({ ok: true, workspace_deleted: rm.ok, workspace_error: rm.error ?? null });
    } else if (["arsip", "restore", "done"].includes(body.action)) {
      const st = body.action === "restore" ? "active" : body.action;
      db.prepare("UPDATE projects SET status=?, updated_at=? WHERE id=?").run(st, now, body.id);
      // F2-A: project selesai = kartu garapan ikut ditutup. Dulu kartu nyangkut
      // status='garap' selamanya: tak muncul di Peluang (GET cuma status=new),
      // tak muncul di Garapan (tab itu list project), dan digest nag
      // "isi outcome di UI" padahal UI-nya nggak ada. Outcome = notes project
      // (prefix penanda [..] dibuang), fallback nama project.
      // Guard status IN ('garap','acc'): 'garap' = jalur manual; 'acc' = kartu
      // yang dibuat executor (hat-exec ambil dari acc, baru set done setelah run)
      // — kalau project ditutup manual saat run belum jalan, kartu harus keluar
      // dari antrean, bukan dieksekusi ulang. Kartu yang SUDAH done tidak ditimpa.
      if (body.action === "done") {
        const proj = db.prepare("SELECT opp_id, notes, name FROM projects WHERE id=?").get(body.id) as
          | { opp_id: number | null; notes: string | null; name: string }
          | undefined;
        if (proj?.opp_id) {
          const outcome =
            (proj.notes ?? "").replace(/^\[[^\]]*\]\s*/, "").trim().slice(0, 500) ||
            `project selesai: ${proj.name}`;
          db.prepare(
            "UPDATE opportunities SET status='done', outcome=?, reward=COALESCE(reward,''), proof_json=?, updated_at=? WHERE id=? AND status IN ('garap','acc')",
          ).run(outcome, JSON.stringify({ via: "project", project_id: body.id, at: now }), now, proj.opp_id);
        }
      }
    } else if (body.action === "phase") {
      // Posisi fase untuk project bertahap (mode=staged). Teks bebas, dipotong 200 char.
      db.prepare("UPDATE projects SET phase=?, updated_at=? WHERE id=?").run(String(body.text ?? "").slice(0, 200), now, body.id);
    } else if (body.action === "reff") {
      db.prepare("UPDATE projects SET reff=?, updated_at=? WHERE id=?").run(String(body.url ?? "").slice(0, 300), now, body.id);
    } else if (body.action === "category") {
      // Jenis kartu bisa dipindah dari UI (mis. ke `airdrop`) — kosakata dibatasi
      // ke daftar yang sama dengan filter, bukan teks bebas.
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
      console.error("[workspace] gagal buat folder:", (e as Error).message); // project tetap jadi, folder menyusul manual
    }
    return NextResponse.json({ ok: true, id: newId });
  }

  // --- add task (URL di title otomatis jadi link — konsisten semua jalur) ---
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

  return NextResponse.json({ error: "url / project_id+title wajib" }, { status: 400 });
}
