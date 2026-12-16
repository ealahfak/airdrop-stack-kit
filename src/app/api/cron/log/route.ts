import { NextResponse } from "next/server";
import db from "@/lib/db";

// F2 jalur assisted (K15): eksekutor menulis proof/outcome ke kartu via Bearer.
//
// F2-C: proof disimpan utuh sampai 60KB; di atas itu dibungkus objek valid.
// Dulu `.slice(0, 4000)` memotong JSON di tengah → proof_json invalid dan
// pembaca (UI/runner) gagal parse tanpa pesan yang jelas.
const PROOF_MAX = 60000;
function safeProof(proof: unknown): string | null {
  if (proof == null) return null;
  let s: string;
  try {
    s = JSON.stringify(proof);
  } catch {
    return JSON.stringify({ truncated: true, error: "unserializable" });
  }
  if (s.length <= PROOF_MAX) return s;
  return JSON.stringify({ truncated: true, len: s.length, preview: s.slice(0, PROOF_MAX - 1000) });
}

export async function POST(req: Request) {
  const { id, status, outcome, reward, proof } = (await req.json().catch(() => ({}))) as {
    id?: number; status?: string; outcome?: string; reward?: string; proof?: unknown;
  };
  if (!id || !status || !outcome) {
    return NextResponse.json({ error: "id + status + outcome wajib" }, { status: 400 });
  }
  if (!["garap", "done", "skip"].includes(status)) {
    return NextResponse.json({ error: "status garap|done|skip" }, { status: 400 });
  }
  const now = new Date().toISOString();
  const proofJson = safeProof(proof);
  // F2-B: 0 changes = kartu nggak ada → 404. Dulu balas {"ok":true, card:undefined}
  // sehingga runner yang log ke kartu terhapus dikiranya sukses.
  let r: { changes: number };
  if (status === "garap") {
    r = db.prepare("UPDATE opportunities SET status='garap', updated_at=? WHERE id=?").run(now, id);
  } else {
    r = db.prepare("UPDATE opportunities SET status=?, outcome=?, reward=?, proof_json=?, updated_at=? WHERE id=?").run(
      status, String(outcome).trim().slice(0, 500), String(reward ?? "").slice(0, 100), proofJson, now, id,
    );
  }
  if (!r.changes) return NextResponse.json({ error: "kartu nggak ada" }, { status: 404 });
  const card = db.prepare("SELECT id, name, status FROM opportunities WHERE id=?").get(id);
  return NextResponse.json({ ok: true, card });
}
