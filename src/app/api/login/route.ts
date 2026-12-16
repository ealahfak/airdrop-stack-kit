import { NextResponse } from "next/server";
import db from "@/lib/db";
import { verifyTelegramInitData } from "@/lib/telegramAuth";
import { authToken } from "@/lib/authEpoch";

// PIN login rate limit: max 5 failures / minute (in-memory sliding window, single-user).
const tries: number[] = [];
const MAX = 5;

async function cookieResponse(req: Request) {
  // Without a PIN the cookie token is sha256("at:")[:16] — a public constant. Reject.
  if (!process.env.APP_PIN) {
    return NextResponse.json({ error: "auth is not configured" }, { status: 503 });
  }
  // One derivation source shared with the proxy (lib/authEpoch) — otherwise the cookie
  // issued here would not match what the proxy validates.
  const tok = await authToken(process.env.APP_PIN);
  const res = NextResponse.json({ ok: true });
  // Secure only over https (public behind Apache) — loopback http scripts need the cookie to work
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

  // Mini App: the "/" document gets a 307 to /login (a document request cannot carry
  // headers), so initData is exchanged for a cookie here — the proxy stays the single door.
  const initData = req.headers.get("x-telegram-init-data") ?? body.initData ?? "";
  if (initData) {
    const v = await verifyTelegramInitData(initData);
    const allowed = (process.env.TELEGRAM_ALLOWED_ID ?? "").trim();
    // Fail-closed: an empty whitelist kills the initData path (before: every account).
    if (!allowed || !v.ok || !v.userId || v.userId !== allowed) {
      return NextResponse.json({ error: "invalid initData" }, { status: 401 });
    }
    return cookieResponse(req);
  }

  const now = Date.now();
  while (tries.length && tries[0] < now - 60_000) tries.shift();
  if (tries.length >= MAX) {
    return NextResponse.json({ error: "too many attempts — wait 1 minute" }, { status: 429 });
  }

  if (!process.env.APP_PIN || body.pin !== process.env.APP_PIN) {
    tries.push(now);
    return NextResponse.json({ error: "wrong pin" }, { status: 401 });
  }
  tries.length = 0; // a success resets it
  return cookieResponse(req);
}
