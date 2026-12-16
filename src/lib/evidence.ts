import fs from "fs";
import path from "path";
import Database from "better-sqlite3";
import db from "@/lib/db";
import { AA_STATE_DB } from "@/lib/aaHome";

// Source of "what was used/filled in" for one job card.
// Dua DB: tracker (exec_runs/exec_steps/proof) + airdrop-agent (identitas,
// social accounts, checkins, gas). Both are read read-only, a read failure = null
// (the page still renders — the same fail-open pattern as workspace).
const AA_DB = AA_STATE_DB;

export type EvidenceRun = {
  id: string; at: string | null; status: string; verdict: string | null;
  reason: string | null; steps: number; template: string | null;
};
export type EvidenceStep = {
  seq: number; verb: string | null; label: string | null; ok: number | null; detail: string | null;
  note?: string;
};
export type Evidence = {
  identity: string;
  socials: Array<{ platform: string; handle: string }>;
  emails: string[];
  evm: string | null;
  runs: EvidenceRun[];
  steps: EvidenceStep[];
  checkins: Array<{ day: string; status: string }>;
  gas: Array<{ chain: string; amount: string }>;
  proof: { file: string | null; verdict: string | null; text: string | null } | null;
};

/** Step rows are written twice by the tailer (partial then final) — take the ok one. */
function dedupeSteps(rows: EvidenceStep[]): EvidenceStep[] {
  const bySeq = new Map<number, EvidenceStep>();
  for (const r of rows) {
    const prev = bySeq.get(r.seq);
    if (!prev || (prev.ok == null && r.ok != null)) bySeq.set(r.seq, r);
  }
  return [...bySeq.values()].sort((a, b) => a.seq - b.seq);
}

/** One-line summary from `detail`. The detail in the DB is often TRUNCATED (81 chars)
 *  so JSON.parse fails — the regex patches the addresses/filenames still intact. */
function stepNote(detail: string | null): string {
  if (!detail) return "";
  try {
    const j = JSON.parse(detail) as { address?: string; screenshot?: string };
    if (j.address) return j.address;
    if (j.screenshot) return String(j.screenshot).split("/").pop() ?? "";
  } catch { /* truncated — fall back to the regex */ }
  const addr = detail.match(/"(?:address)"\s*:\s*"(0x[0-9a-fA-F]{40})"/);
  if (addr) return addr[1];
  const shot = detail.match(/([A-Za-z0-9._-]+\.png)/);
  return shot ? shot[1] : "";
}

export function projectEvidence(cardId: number | null): Evidence {
  const runs = cardId
    ? (db
        .prepare(
          "SELECT id, started_at AS at, status, verdict, reason, steps, template " +
            "FROM exec_runs WHERE card_id=? ORDER BY started_at DESC LIMIT 5",
        )
        .all(cardId) as EvidenceRun[])
    : [];
  const last = runs[0];
  const identity = last
    ? (db.prepare("SELECT identity FROM exec_runs WHERE id=?").get(last.id) as { identity: string } | undefined)
        ?.identity ?? "executor1"
    : "executor1";

  const steps = (
    last
      ? dedupeSteps(
          db
            .prepare("SELECT seq, verb, label, ok, detail FROM exec_steps WHERE run_id=? ORDER BY seq LIMIT 60")
            .all(last.id) as EvidenceStep[],
        )
      : []
  ).map((s) => ({ ...s, note: stepNote(s.detail) }));

  // The address actually used comes from the `sign` step (not the aa DB burner).
  let evm: string | null = null;
  for (const s of [...steps].reverse()) {
    if (s.verb !== "sign") continue;
    if (s.note?.startsWith("0x")) { evm = s.note; break; }
  }

  // A card that never `sign`ed (e.g. form-only) → use the last sign address
  // from any run; the identity is one, so it stays honest (not a guess).
  if (!evm) {
    const rows = db
      .prepare("SELECT detail FROM exec_steps WHERE verb='sign' AND detail LIKE '%address%' ORDER BY id DESC LIMIT 40")
      .all() as Array<{ detail: string }>;
    for (const r of rows) {
      const n = stepNote(r.detail);
      if (n.startsWith("0x")) { evm = n; break; }
    }
  }
  let proof: Evidence["proof"] = null;
  try {
    const row = db.prepare("SELECT proof_json FROM opportunities WHERE id=?").get(cardId ?? -1) as
      | { proof_json: string | null }
      | undefined;
    const pj = JSON.parse(row?.proof_json ?? "null") as Record<string, unknown> | null;
    if (pj) {
      proof = {
        file: (pj.proof_file as string) ?? null,
        verdict: (pj.verdict as string) ?? null,
        text: (pj.text_proof as string) ?? null,
      };
    }
  } catch { /* broken proof = zero */ }

  const out: Evidence = { identity, socials: [], emails: [], evm, runs, steps, checkins: [], gas: [], proof };
  if (!fs.existsSync(AA_DB)) return out;

  let aa: Database.Database | null = null;
  try {
    aa = new Database(AA_DB, { readonly: true, fileMustExist: true });
    const idRow = aa.prepare("SELECT id FROM identities WHERE label=?").get(identity) as
      | { id: string }
      | undefined;
    if (idRow) {
      out.socials = aa
        .prepare("SELECT platform, handle FROM socials WHERE identity_id=? AND status='active' ORDER BY platform")
        .all(idRow.id) as Array<{ platform: string; handle: string }>;
      out.emails = (
        aa.prepare("SELECT address FROM emails WHERE identity_id=? AND status='active'").all(idRow.id) as Array<{ address: string }>
      ).map((r) => r.address);
    }
    if (last?.template) {
      out.checkins = aa
        .prepare("SELECT day, status FROM checkins WHERE project=? ORDER BY day DESC LIMIT 8")
        .all(last.template) as Array<{ day: string; status: string }>;
    }
    // Gas belongs to the IDENTITY (the spend table has no project column) — shown as
    // 30-day context, not per-card attribution. Token rows (wallet = `label#0xtoken`,
    // raw token units) MUST be excluded: without this filter gas figures get mixed
    // with token units and display wrong.
    out.gas = (
      aa.prepare("SELECT chain, SUM(CAST(wei AS REAL)) AS w FROM spend WHERE day >= date('now','-30 day') AND wallet NOT LIKE '%#%' GROUP BY chain")
        .all() as Array<{ chain: string; w: number }>
    ).map((r) => ({ chain: r.chain, amount: (r.w / 1e18).toFixed(5) }));
  } catch {
    /* aa DB missing / locked → the identity section is empty, the rest stays */
  } finally {
    try { aa?.close(); } catch { /* already closed */ }
  }
  return out;
}
