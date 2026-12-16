import { NextResponse, type NextRequest } from "next/server";
import { verifyTelegramInitData } from "@/lib/telegramAuth";
import { authToken } from "@/lib/authEpoch";

const PUBLIC = ["/login", "/api/login", "/api/health"];
// F0-D (30 Nov): PWA assets must be fetchable WITHOUT login, otherwise
// /manifest.webmanifest & /sw.js get a 307 to /login → the install prompt dies and
// the service worker never registers. The content is static, zero user data.
const PUBLIC_ASSET = [
  "/manifest.webmanifest",
  "/sw.js",
  "/icon-192.png",
  "/icon-512.png",
  "/favicon.ico",
];

// Token = sha256(`at:<pin>:<epoch>`) — the epoch comes from data/auth-epoch, so
// "Sign out all sessions" can revoke the cookie without changing APP_PIN.
// (Before the first revoke the file does not exist → the old form sha256(`at:<pin>`).)
const expectedToken = () => authToken(process.env.APP_PIN ?? "");

// v2: satu pintu auth. Nol guest mode, nol mini-app verify (F4), nol route lain.
export default async function proxy(req: NextRequest) {
  const { pathname } = req.nextUrl;
  const pin = process.env.APP_PIN;
  // FAIL-CLOSED (2 Dec): `!pin → next()` used to leave the whole app open with no
  // auth when one env line was missing. This host is public; a missing env must
  // lock, not open.
  if (!pin) {
    if (pathname === "/api/health") return NextResponse.next();
    return pathname.startsWith("/api/")
      ? NextResponse.json({ error: "auth is not configured" }, { status: 503 })
      // Generic message: do not leak env names to the public. Details go to the server log.
      : new NextResponse("auth is not configured", { status: 503 });
  }

  if (PUBLIC.some((p) => pathname === p)) return NextResponse.next();
  if (PUBLIC_ASSET.includes(pathname)) return NextResponse.next();

  // repo scripts / external cron → /api/cron/* & /api/exec/* use Bearer;
// an operator with a valid auth cookie may also read/access exec (Settings UI).
  const cronToken = process.env.CRON_TOKEN;
  if (cronToken && (pathname.startsWith("/api/cron/") || pathname.startsWith("/api/exec/") || pathname.startsWith("/api/aa/"))) {
    if (req.headers.get("authorization") === `Bearer ${cronToken}`) return NextResponse.next();
    const authCookie = req.cookies.get("at_auth")?.value;
    if (authCookie && authCookie.split(".")[0] === (await expectedToken())) return NextResponse.next();
    return NextResponse.json({ error: "unauthorized" }, { status: 401 });
  }

  const authCookie = req.cookies.get("at_auth")?.value;
  if (authCookie && authCookie.split(".")[0] === (await expectedToken())) {
    return NextResponse.next();
  }
  // Mini App: no PIN cookie, verified initData + id on the whitelist = full read-write access
  const initData = req.headers.get("x-telegram-init-data");
  if (initData) {
    const v = await verifyTelegramInitData(initData);
    const allowed = (process.env.TELEGRAM_ALLOWED_ID ?? "").trim();
    // The whitelist MUST be populated. `!allowed` used to mean "every Telegram account
    // is allowed" — one missing env line = the app open to anyone.
    if (v.ok && v.userId && allowed && v.userId === allowed) {
      return NextResponse.next();
    }
  }

  if (pathname.startsWith("/api/")) {
    return NextResponse.json({ error: "unauthorized" }, { status: 401 });
  }
  return NextResponse.redirect(new URL("/login", req.url));
}

export const config = {
  matcher: ["/((?!_next/static|_next/image|favicon.ico).*)"],
};
