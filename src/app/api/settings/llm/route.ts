import { NextResponse } from "next/server";
import db from "@/lib/db";

// Kontrol LLM v2: app NOL inline LLM (K2). Section ini = flag yang dibaca cron
// agent saat enrichment/insight — agent yang memanggil LLM-nya, bukan app.
const KEYS = new Set(["llm_enabled", "llm_provider", "llm_func_enrich", "llm_func_digest_insight", "llm_func_missions", "llm_func_eval", "llm_func_research", "llm_func_updates", "llm_model", "llm_breaker_fails", "exec_enabled", "exec_identity", "exec_daily_max", "exec_lock", "aa_llm_provider", "aa_llm_model", "aa_llm_enabled", "aa_llm_chat", "aa_llm_radar", "aa_llm_step", "aa_llm_dsl"]);

export async function GET() {
  const rows = db.prepare("SELECT key, value FROM settings WHERE (key LIKE 'llm_%' OR key LIKE 'exec_%' OR key LIKE 'aa_llm_%') ORDER BY key").all() as Array<{ key: string; value: string }>;
  return NextResponse.json({ llm: Object.fromEntries(rows.map((r) => [r.key, r.value])) });
}

// Key yang WAJIB angka — hat-exec/hat-enrich melakukan int() dan mati kalau dapat "abc".
const INT_KEYS = new Set(["llm_breaker_fails", "exec_daily_max", "exec_lock", "exec_enabled"]);

export async function POST(req: Request) {
  const body = (await req.json().catch(() => ({}))) as Record<string, string>;
  const updates = Object.entries(body).filter(([k]) => KEYS.has(k));
  if (!updates.length) return NextResponse.json({ error: "tidak ada key yang dikenal" }, { status: 400 });
  for (const [k, v] of updates) {
    const val = String(v).slice(0, 120);
    if (INT_KEYS.has(k) && !/^-?\d+$/.test(val.trim())) {
      return NextResponse.json({ error: `${k} harus angka bulat (dapat '${val.slice(0, 20)}')` }, { status: 400 });
    }
    db.prepare("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)").run(k, val);
  }
  return NextResponse.json({ ok: true });
}
