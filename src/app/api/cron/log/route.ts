import { NextResponse } from "next/server";
import db from "@/lib/db";

// F2 assisted path (K15): the executor writes proof/outcome to the card via Bearer.
//
// F2-C: the proof is stored whole up to 60KB; above that it is wrapped in a valid object.
// `.slice(0, 4000)` used to cut the JSON in half → proof_json became invalid and
// readers (UI/runner) failed to parse with no clear message.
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
    return NextResponse.json({ error: "id + status + outcome required" }, { status: 400 });
  }
  if (!["garap", "done", "skip"].includes(status)) {
    return NextResponse.json({ error: "status garap|done|skip" }, { status: 400 });
  }
  const now = new Date().toISOString();
  const proofJson = safeProof(proof);
  // F2-B: 0 changes = card not found → 404. It used to reply {"ok":true, card:undefined}
  // so a runner logging to a deleted card thought it succeeded.
  let r: { changes: number };
  if (status === "garap") {
    r = db.prepare("UPDATE opportunities SET status='garap', updated_at=? WHERE id=?").run(now, id);
  } else {
    r = db.prepare("UPDATE opportunities SET status=?, outcome=?, reward=?, proof_json=?, updated_at=? WHERE id=?").run(
      status, String(outcome).trim().slice(0, 500), String(reward ?? "").slice(0, 100), proofJson, now, id,
    );
  }
  if (!r.changes) return NextResponse.json({ error: "card not found" }, { status: 404 });
  const card = db.prepare("SELECT id, name, status FROM opportunities WHERE id=?").get(id);
  return NextResponse.json({ ok: true, card });
}
