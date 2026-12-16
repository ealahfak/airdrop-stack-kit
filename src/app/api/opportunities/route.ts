import { NextResponse } from "next/server";
import db from "@/lib/db";

// Daftar kartu Peluang + aksi garap/skip/outcome (F2 awal — endpoint inti dulu).
export async function GET(req: Request) {
  const status = new URL(req.url).searchParams.get("status") ?? "new";
  // Sertakan verdict probe (hat-probe F7a) supaya hasil cek otomatis TERLIHAT
  // di kartu. Dulu verdict cuma ditulis ke settings dan tidak pernah dibaca
  // siapa pun — kartu duduk di antrean tanpa indikator apa pun.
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
              -- lewat COALESCE di atas supaya tooltip kartu eskalasi tidak kosong.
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
  if (!id || !action) return NextResponse.json({ error: "id + action wajib" }, { status: 400 });
  const now = new Date().toISOString();
  // F2-B: setiap UPDATE dicek `changes` — dulu id hantu balas {"ok":true}
  // (runner yang log ke kartu terhapus dikiranya sukses). 0 changes = 404,
  // dengan pesan beda utk guard status (kartu ada tapi statusnya bukan itu).
  let r: { changes: number } | null = null;
  let miss = "kartu nggak ada";
  if (action === "garap") {
    r = db.prepare("UPDATE opportunities SET status='garap', updated_at=? WHERE id=? AND status='new'").run(now, id);
    miss = "kartu nggak ada / status bukan new";
  } else if (action === "done") {
    const out = String(outcome ?? "").trim().slice(0, 500);
    if (!out) return NextResponse.json({ error: "outcome wajib utk done" }, { status: 400 });
    // Tandai asal penyelesaian: manual (operator) vs exec (runner). Dulu kartu done
    // manual dibiarkan proof_json NULL → tak bisa dibedakan dari "done" tanpa bukti.
    // Runner menulis via='exec' + proof_file; manual menulis via='manual'.
    const proof = JSON.stringify({ via: "manual", at: now });
    // F2-C2: JANGAN menimpa proof yang sudah ada. Kartu yang pernah ditutup
    // runner (via='exec' + proof_file) lalu outcome-nya diedit manual tidak boleh
    // kehilangan bukti eksekusinya. COALESCE(NULLIF(...)) = pertahankan yang lama.
    r = db.prepare(
      "UPDATE opportunities SET status='done', outcome=?, reward=?, proof_json=COALESCE(NULLIF(proof_json,''), ?), updated_at=? WHERE id=?",
    ).run(out, String(reward ?? "").slice(0, 100), proof, now, id);
  } else if (action === "skip") {
    const why = String(outcome ?? "").trim().slice(0, 200);
    if (!why) return NextResponse.json({ error: "alasan skip wajib (K8)" }, { status: 400 });
    r = db.prepare("UPDATE opportunities SET status='skip', outcome=?, updated_at=? WHERE id=?").run(why, now, id);
  } else if (action === "acc") {
    // V1 (3 Des): 🚀 Auto TIDAK lagi langsung ke antrean `acc`. Kartu masuk `valid`
    // dulu → tab Agent section 🧪 Validasi → tombol Kerjakan → verdict ready →
    // "Masuk antrean". Jalur lama (langsung acc) sengaja diputus supaya template
    // diperiksa sebelum executor menyentuhnya.
    r = db.prepare("UPDATE opportunities SET status='valid', updated_at=? WHERE id=? AND status='new'").run(now, id);
    miss = "kartu nggak ada / status bukan new";
  } else if (action === "unacc") {
    r = db.prepare("UPDATE opportunities SET status='new', updated_at=? WHERE id=? AND status IN ('acc','valid')").run(now, id);
    miss = "kartu nggak ada / status bukan acc|valid";
  } else {
    return NextResponse.json({ error: "action nggak dikenal" }, { status: 400 });
  }
  if (!r || r.changes === 0) return NextResponse.json({ error: miss }, { status: 404 });
  return NextResponse.json({ ok: true });
}
