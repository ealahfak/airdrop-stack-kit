import { NextResponse } from "next/server";
import db from "@/lib/db";

// Opportunities card list + garap/skip/outcome actions (early F2 — core endpoint first).
export async function GET(req: Request) {
  const status = new URL(req.url).searchParams.get("status") ?? "new";
  // Include the probe verdict (hat-probe F7a) so the automatic check result is VISIBLE
  // on the card. The verdict used to be written to settings and never read by
  // anyone — the card sat in the queue with no indicator at all.
  const rows = db
    .prepare(
      `SELECT o.*,
              COALESCE(json_extract(s.value, '$.verdict'),    json_extract(e.value, '$.verdict'))    AS probe_verdict,
              COALESCE(json_extract(s.value, '$.probed_at'),  json_extract(e.value, '$.probed_at'))  AS probed_at,
              COALESCE(json_extract(s.value, '$.fields'),     json_extract(e.value, '$.fields'))     AS probe_fields,
              COALESCE(json_extract(s.value, '$.elements'),   json_extract(e.value, '$.elements'))   AS probe_elements,
              COALESCE(json_extract(s.value, '$.title'),      json_extract(e.value, '$.title'))      AS probe_title,
              COALESCE(json_extract(s.value, '$.url'),        json_extract(e.value, '$.url'))        AS probe_url,
              COALESCE(json_extract(s.value, '$.screenshot'), json_extract(e.value, '$.screenshot')) AS probe_shot,
              COALESCE(json_extract(s.value, '$.n_probe'),    json_extract(e.value, '$.n_probe'))    AS probe_n,
              -- Eskalasi (2x ambigu) punya barisnya sendiri; verdict-nya dibaca
              -- through COALESCE above so the escalation card tooltip is never empty.
              CASE WHEN e.key IS NOT NULL THEN 1 ELSE 0 END AS probe_escalated
         FROM opportunities o
         LEFT JOIN settings s ON s.key = 'template_probe:' || o.id
         LEFT JOIN settings e ON e.key = 'probe_escalate:' || o.id
        WHERE o.status = ?
        ORDER BY o.created_at DESC LIMIT 100`
    )
    .all(status);
  return NextResponse.json({ opportunities: rows });
}

export async function POST(req: Request) {
  const { id, action, outcome, reward } = (await req.json().catch(() => ({}))) as {
    id?: number; action?: string; outcome?: string; reward?: string;
  };
  if (!id || !action) return NextResponse.json({ error: "id + action required" }, { status: 400 });
  const now = new Date().toISOString();
  // F2-B: every UPDATE checks `changes` — a ghost id used to get {"ok":true}
  // (a runner logging to a deleted card thought it succeeded). 0 changes = 404,
  // with a different message for the status guard (the card exists but not in that status).
  let r: { changes: number } | null = null;
  let miss = "card not found";
  if (action === "garap") {
    r = db.prepare("UPDATE opportunities SET status='garap', updated_at=? WHERE id=? AND status='new'").run(now, id);
    miss = "card not found / status is not new";
  } else if (action === "done") {
    const out = String(outcome ?? "").trim().slice(0, 500);
    if (!out) return NextResponse.json({ error: "outcome required for done" }, { status: 400 });
    // Record where the completion came from: manual (operator) vs exec (runner). A done card
    // done by hand left proof_json NULL → indistinguishable from "done" with no proof.
    // Runner menulis via='exec' + proof_file; manual menulis via='manual'.
    const proof = JSON.stringify({ via: "manual", at: now });
    // F2-C2: do NOT overwrite an existing proof. A card once closed
    // by the runner (via='exec' + proof_file) and then edited by hand must not
    // lose its execution proof. COALESCE(NULLIF(...)) = keep the old one.
    r = db.prepare(
      "UPDATE opportunities SET status='done', outcome=?, reward=?, proof_json=COALESCE(NULLIF(proof_json,''), ?), updated_at=? WHERE id=?",
    ).run(out, String(reward ?? "").slice(0, 100), proof, now, id);
  } else if (action === "skip") {
    const why = String(outcome ?? "").trim().slice(0, 200);
    if (!why) return NextResponse.json({ error: "skip reason required (K8)" }, { status: 400 });
    r = db.prepare("UPDATE opportunities SET status='skip', outcome=?, updated_at=? WHERE id=?").run(why, now, id);
  } else if (action === "acc") {
    // V1 (3 Dec): 🚀 Auto no longer goes straight to the `acc` queue. The card enters `valid`
    // first → Agent tab 🧪 Validation section → Work button → verdict ready →
    // "Enter queue". The old path (straight to acc) was cut on purpose so the template
    // is checked before the executor touches it.
    r = db.prepare("UPDATE opportunities SET status='valid', updated_at=? WHERE id=? AND status='new'").run(now, id);
    miss = "card not found / status is not new";
  } else if (action === "unacc") {
    r = db.prepare("UPDATE opportunities SET status='new', updated_at=? WHERE id=? AND status IN ('acc','valid')").run(now, id);
    miss = "card not found / status is not acc|valid";
  } else {
    return NextResponse.json({ error: "action nggak dikenal" }, { status: 400 });
  }
  if (!r || r.changes === 0) return NextResponse.json({ error: miss }, { status: 404 });
  return NextResponse.json({ ok: true });
}
