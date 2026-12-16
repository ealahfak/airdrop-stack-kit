import { NextResponse } from "next/server";
import fs from "node:fs";
import db from "@/lib/db";

// Gate AA — scope gate + checkbox fungsi LLM. Sumber kebenaran = tabel settings,
// jembatan ke aa = ~/.airdrop-agent/.env via scripts/hat-aa-env-sync.py.
// GET baca .env LIVE (bukan salinan) → UI tidak bisa drift dari yang dibaca aa.
const ENV_PATH = "./data/aa-home/.env";
const SCOPES = ["mainnet", "semua", "mati"];
const FUNCS = ["chat", "radar", "step", "dsl"];

type Live = { scope: string; switches: Record<string, string> };

function readLive(): Live {
  const out: Live = { scope: "", switches: {} };
  let txt = "";
  try {
    txt = fs.readFileSync(ENV_PATH, "utf8");
  } catch {
    return out;
  }
  for (const line of txt.split("\n")) {
    const k = line.split("=", 1)[0].trim();
    const v = line.slice(line.indexOf("=") + 1).trim();
    if (line.indexOf("=") < 0) continue;
    if (k === "AA_GATE_SCOPE") out.scope = v;
    if (k.startsWith("AA_LLM_")) out.switches[k.slice(7).toLowerCase()] = v;
  }
  return out;
}

function settings(): Record<string, string> {
  const rows = db.prepare("SELECT key, value FROM settings WHERE key='aa_gate_scope' OR key LIKE 'aa_llm_%' ORDER BY key").all() as Array<{ key: string; value: string }>;
  return Object.fromEntries(rows.map((r) => [r.key, r.value]));
}

export async function GET() {
  const live = readLive();
  return NextResponse.json({
    ok: true,
    live,
    settings: settings(),
    // nilai efektif: .env menang kalau ada, kalau tidak default
    scope: live.scope || "mainnet",
    switches: Object.fromEntries(FUNCS.map((f) => [f, live.switches[f] ?? "1"])),
  });
}

// POST {aa_gate_scope?, aa_llm_chat?, aa_llm_radar?, aa_llm_step?, aa_llm_dsl?}
// Tulis settings → jalankan sync → balas nilai LIVE sesudahnya (bukan apa yang diminta).
export async function POST(req: Request) {
  try {
    const body = (await req.json().catch(() => ({}))) as Record<string, string>;
    const known = ["aa_gate_scope", ...FUNCS.map((f) => `aa_llm_${f}`)];
    const updates = Object.entries(body).filter(([k]) => known.includes(k));
    if (!updates.length) return NextResponse.json({ error: "tidak ada key yang dikenal" }, { status: 400 });

    if (body.aa_gate_scope && !SCOPES.includes(body.aa_gate_scope)) {
      return NextResponse.json({ error: `scope harus ${SCOPES.join("|")}` }, { status: 400 });
    }
    for (const [k, v] of updates) {
      const val = String(v).trim().slice(0, 40);
      if (k !== "aa_gate_scope" && !["0", "1"].includes(val)) {
        return NextResponse.json({ error: `${k} harus 0 atau 1` }, { status: 400 });
      }
      db.prepare("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)").run(k, val);
    }

    let sync: any = { ok: false, why: "belum jalan" };
    try {
      const { execFileSync } = await import("child_process");
      const raw = execFileSync("python3", ["./scripts/hat-aa-env-sync.py"], {
        timeout: 30000,
        env: { ...process.env, HOME: process.env.HOME ?? "/home/user" },
      });
      sync = JSON.parse(String(raw).trim().split("\n").pop() || "{}");
    } catch (e: any) {
      sync = { ok: false, why: String(e?.message ?? e).slice(0, 200) };
    }

    const live = readLive();
    return NextResponse.json({ ok: sync.ok !== false, sync, live, scope: live.scope || "mainnet", switches: live.switches });
  } catch (e: any) {
    return NextResponse.json({ error: `gagal: ${e.message}` }, { status: 500 });
  }
}
