import { NextResponse } from "next/server";
import db from "@/lib/db";
import { verifyTelegramInitData } from "@/lib/telegramAuth";
import { authToken } from "@/lib/authEpoch";

// Rate-limit login PIN: maks 5 gagal / menit (window geser in-memory, single-user).
const tries: number[] = [];
const MAX = 5;

async function cookieResponse(req: Request) {
  // Tanpa PIN, token cookie = sha256("at:")[:16] — konstanta publik. Tolak.
  if (!process.env.APP_PIN) {
    return NextResponse.json({ error: "auth belum dikonfigurasi" }, { status: 503 });
  }
  // Satu sumber derivasi dengan proxy (lib/authEpoch) — kalau tidak, cookie
  // yang diterbitkan di sini tidak akan cocok dengan yang divalidasi proxy.
  const tok = await authToken(process.env.APP_PIN);
  const res = NextResponse.json({ ok: true });
  // Secure hanya di https (publik behind Apache) — loopback http script perlu cookie jalan
  const proto = req.headers.get("x-forwarded-proto") ?? (req.url.startsWith("https") ? "https" : "http");
  res.cookies.set("at_auth", tok, {
    httpOnly: true,
    sameSite: "lax",
    secure: proto === "https",
    maxAge: 60 * 60 * 24 * 30,
    path: "/",
  });
  return res;
}

export async function POST(req: Request) {
  const body = await req.json().catch(() => ({}) as { pin?: string; initData?: string });

  // Mini App: dokumen "/" kena 307 ke /login (request dokumen nggak bisa bawa
  // header), jadi initData ditukar jadi cookie di sini — proxy tetap satu pintu.
  const initData = req.headers.get("x-telegram-init-data") ?? body.initData ?? "";
  if (initData) {
    const v = await verifyTelegramInitData(initData);
    const allowed = (process.env.TELEGRAM_ALLOWED_ID ?? "").trim();
    // Fail-closed: whitelist kosong = jalur initData mati (dulu: semua akun).
    if (!allowed || !v.ok || !v.userId || v.userId !== allowed) {
      return NextResponse.json({ error: "initData tidak sah" }, { status: 401 });
    }
    return cookieResponse(req);
  }

  const now = Date.now();
  while (tries.length && tries[0] < now - 60_000) tries.shift();
  if (tries.length >= MAX) {
    return NextResponse.json({ error: "terlalu banyak percobaan — tunggu 1 menit" }, { status: 429 });
  }

  if (!process.env.APP_PIN || body.pin !== process.env.APP_PIN) {
    tries.push(now);
    return NextResponse.json({ error: "pin salah" }, { status: 401 });
  }
  tries.length = 0; // sukses reset
  return cookieResponse(req);
}
