import { NextResponse } from "next/server";
import db from "@/lib/db";
import { AA_HOME, AA_BIN } from "@/lib/aaHome";

// mode_state = sumber kebenaran mode semi/auto (standby|semi|auto|off).
// Satu setting `agent_mode`; ModeBanner (tab Agent semi + auto + Setelan) sinkron.
const VALID = new Set(["off", "standby", "semi", "auto"]);

function get(): string {
  return (db.prepare("SELECT value FROM settings WHERE key='agent_mode'").get() as { value?: string } | undefined)?.value ?? "standby";
}

export async function GET() {
  const mode = get();
  return NextResponse.json({
    ok: true,
    mode,
    // daftar yang terkunci berdasarkan mode
    semi_locked: mode === "auto",
    auto_locked: mode === "semi",
    exec_enabled: (db.prepare("SELECT value FROM settings WHERE key='exec_enabled'").get() as { value?: string } | undefined)?.value ?? "0",
  });
}

// POST {mode} — atomik + mutual exclusion: semi→auto mematikan exec_enabled
// (hat-exec berhenti), auto→semi sebaliknya. Guard race via UPDATE ... WHERE.
export async function POST(req: Request) {
  try {
    const body = await req.json();
    const want = body?.mode as string | undefined;
    if (!want || !VALID.has(want)) {
      return NextResponse.json({ error: "mode harus off|standby|semi|auto" }, { status: 400 });
    }
    // pastikan baris agent_mode ada (kalau belum pernah di-set) — UPSERT seed
    db.prepare("INSERT OR IGNORE INTO settings(key,value) VALUES('agent_mode','standby')").run();
    const cur = get();
    if (want === cur) return NextResponse.json({ ok: true, mode: cur, unchanged: true });

    // A7 (7 Des): guard aa mode DULU, sebelum CAS. Dulu cek sesudah → CAS sudah
    // menulis agent_mode=auto, guard gagal return 409, state mode=auto TANPA
    // guard (autopilot cron jalan walau turbo/unable). Cek dulu = tolak murni.
    if (want === "auto") {
      let aaMode = "";
      try {
        const { execFileSync } = await import("child_process");
        aaMode = JSON.parse(String(execFileSync(
          AA_BIN, ["mode"],
          { env: { ...process.env, AIRDROP_HOME: AA_HOME }, timeout: 15000 },
        )))?.data?.mode ?? "";
      } catch { /* aa tidak tersedia → tolak (fail-safe) */ }
      if (aaMode !== "balanced" && aaMode !== "safe") {
        return NextResponse.json(
          aaMode === "turbo"
            ? { error: "mode aa TURBO — auto pilot menolak aktif. Set aa mode balanced dulu (aa mode balanced)." }
            : { error: "gagal verifikasi mode aa (kosong/gagal baca) — auto pilot menolak aktif." },
          { status: 409 },
        );
      }
    }

    // atomic compare-and-swap: hanya menang kalau belum berubah sejak dibaca.
    const r = db.prepare("UPDATE settings SET value=? WHERE key='agent_mode' AND value=?").run(want, cur);
    if (r.changes === 0) {
      return NextResponse.json({ error: "mode berubah bersamaan (race)" }, { status: 409 });
    }
    // Mutual exclusion dua driver: semi→auto matikan executor semi; auto→semi
    // kembalikan (asimetri dulu: pindah balik tidak pernah menyalakan lagi).
    // P2 (7 Des): transisi KE standby/off juga WAJIB mematikan executor (janji UI
    // "Standby — tidak ada yang berjalan"), dan transisi KEMBALI ke semi dari
    // standby/off menyalakannya. Mode = satu sumber: executor mengikuti mode.
    if (want === "auto" || want === "standby" || want === "off") {
      db.prepare("UPDATE settings SET value='0' WHERE key='exec_enabled'").run();
    } else if (want === "semi" && cur !== "semi") {
      db.prepare("UPDATE settings SET value='1' WHERE key='exec_enabled'").run();
    }
    return NextResponse.json({ ok: true, mode: want, from: cur });
  } catch (e: any) {
    return NextResponse.json({ error: `gagal: ${e.message}` }, { status: 500 });
  }
}
