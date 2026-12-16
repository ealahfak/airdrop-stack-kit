import { NextResponse } from "next/server";
import fs from "fs";
import path from "path";
import yaml from "js-yaml";
import { AA_HOME } from "@/lib/aaHome";

// Tab Setup Auto Pilot: baca/tulis autopilot.yaml aa. GET = tampilkan yang
// akan diubah; POST = "Terapkan" (verifikasi file berubah). Satu kebenaran:
// file aa itu sendiri — bukan duplikat di settings tracker.
const AP = path.join(AA_HOME, "autopilot.yaml");

// Key yang boleh diubah dari Setup — dibatasi preventif (jangan acak seluruh file).
const TOP = new Set(["enabled", "max_quests_per_run", "active_hours"]);
const MODULES = new Set(["campaign", "chat", "daily", "faucet", "follow", "quests", "radar", "warm"]);
const INTERVALS = new Set(["campaign_min", "chat_min", "daily_min", "faucet_min", "follow_min", "quests_min", "radar_min", "warm_min"]);
const LIMITS = new Set(["quests", "tx"]);

export async function GET() {
  try {
    const raw = fs.readFileSync(AP, "utf8");
    const parsed = yaml.load(raw) ?? {};
    return NextResponse.json({ ok: true, path: AP, raw, parsed });
  } catch (e: any) {
    return NextResponse.json({ ok: false, error: `tidak bisa baca ${AP}: ${e.message}` }, { status: 500 });
  }
}

// POST {patch: {enabled:true, "modules.quests":true, "intervals.quests_min":8, "limit_per_day.quests":25, max_quests_per_run:1}}
// Jalur aman: parse yaml → terapkan hanya alamat yang diizinkan → dump → verifikasi md5 berubah.
export async function POST(req: Request) {
  let body: any;
  try {
    body = await req.json();
  } catch {
    return NextResponse.json({ error: "body json rusak" }, { status: 400 });
  }
  const patch = body?.patch as Record<string, any> | undefined;
  if (!patch || typeof patch !== "object") {
    return NextResponse.json({ error: "perlu {patch:{...}}" }, { status: 400 });
  }
  const keys = Object.keys(patch);
  if (!keys.length) return NextResponse.json({ error: "patch kosong" }, { status: 400 });

  // validasi alamat
  for (const k of keys) {
    const ok =
      TOP.has(k) ||
      (k.startsWith("modules.") && MODULES.has(k.slice("modules.".length))) ||
      (k.startsWith("intervals.") && INTERVALS.has(k.slice("intervals.".length))) ||
      (k.startsWith("limit_per_day.") && LIMITS.has(k.slice("limit_per_day.".length)));
    if (!ok) return NextResponse.json({ error: `key tidak diizinkan: ${k}` }, { status: 400 });
  }

  let cfg: any;
  try {
    cfg = yaml.load(fs.readFileSync(AP, "utf8")) ?? {};
  } catch (e: any) {
    return NextResponse.json({ error: `autopilot.yaml korup: ${e.message}` }, { status: 500 });
  }
  for (const [k, v] of Object.entries(patch)) {
    const valid = v === true || v === false || (typeof v === "number" && Number.isFinite(v)) || (typeof v === "string" && Array.isArray(cfg.active_hours));
    let val: any = v;
    // jaga type: boolean untuk enabled/modules, number untuk interval/limit/max_quests
    if (k === "enabled" || k.startsWith("modules.")) val = Boolean(v);
    if (k.startsWith("intervals.") || k.startsWith("limit_per_day.") || k === "max_quests_per_run") val = Number(v);
    if (k === "active_hours") val = Array.isArray(v) ? v : [7, 24];
    if (k.includes(".") && !TOP.has(k)) {
      const [sec, sub] = k.split(".");
      cfg[sec] = cfg[sec] ?? {};
      cfg[sec][sub] = val;
    } else {
      cfg[k] = val;
    }
  }
  try {
    const next = yaml.dump(cfg, { sortKeys: false, lineWidth: 200, noRefs: true });
    fs.writeFileSync(AP, next);
    // verifikasi: file berubah + valid yaml
    const check = yaml.load(fs.readFileSync(AP, "utf8"));
    if (!check || JSON.stringify(check) !== JSON.stringify(cfg)) {
      return NextResponse.json({ error: "verifikasi tulis gagal" }, { status: 500 });
    }
    return NextResponse.json({ ok: true, path: AP });
  } catch (e: any) {
    return NextResponse.json({ error: `tulis gagal: ${e.message}` }, { status: 500 });
  }
}
