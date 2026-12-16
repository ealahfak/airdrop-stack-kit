import { NextResponse, type NextRequest } from "next/server";
import { verifyTelegramInitData } from "@/lib/telegramAuth";
import { authToken } from "@/lib/authEpoch";

const PUBLIC = ["/login", "/api/login", "/api/health"];
// F0-D (30 Nov): aset PWA harus bisa diambil TANPA login, kalau tidak
// /manifest.webmanifest & /sw.js kena 307 ke /login → install prompt mati dan
// service worker tidak pernah terdaftar. Isinya statis, nol data pengguna.
const PUBLIC_ASSET = [
  "/manifest.webmanifest",
  "/sw.js",
  "/icon-192.png",
  "/icon-512.png",
  "/favicon.ico",
];

// Token = sha256(`at:<pin>:<epoch>`) — epoch dari data/auth-epoch, jadi
// "Keluar semua sesi" bisa mencabut cookie tanpa mengganti APP_PIN.
// (Sebelum revoke pertama file belum ada → bentuk lama sha256(`at:<pin>`).)
const expectedToken = () => authToken(process.env.APP_PIN ?? "");

// v2: satu pintu auth. Nol guest mode, nol mini-app verify (F4), nol route lain.
export default async function proxy(req: NextRequest) {
  const { pathname } = req.nextUrl;
  const pin = process.env.APP_PIN;
  // FAIL-CLOSED (2 Des): dulu `!pin → next()` = seluruh app terbuka tanpa
  // auth kalau satu baris env hilang. Host ini publik; env hilang harus
  // mengunci, bukan membuka.
  if (!pin) {
    if (pathname === "/api/health") return NextResponse.next();
    return pathname.startsWith("/api/")
      ? NextResponse.json({ error: "auth belum dikonfigurasi" }, { status: 503 })
      // Pesan generik: jangan bocorkan nama env ke publik. Detailnya di log server.
      : new NextResponse("auth belum dikonfigurasi", { status: 503 });
  }

  if (PUBLIC.some((p) => pathname === p)) return NextResponse.next();
  if (PUBLIC_ASSET.includes(pathname)) return NextResponse.next();

  // script repo / cron eksternal → /api/cron/* & /api/exec/* pakai Bearer;
// operator ber-cookie auth sah juga boleh baca/akses exec (UI Setelan).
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
  // Mini App: tanpa cookie PIN, initData terverifikasi + id di whitelist = akses baca-tulis penuh
  const initData = req.headers.get("x-telegram-init-data");
  if (initData) {
    const v = await verifyTelegramInitData(initData);
    const allowed = (process.env.TELEGRAM_ALLOWED_ID ?? "").trim();
    // Whitelist WAJIB terisi. `!allowed` dulu berarti "semua akun Telegram
    // boleh" — satu baris env hilang = app terbuka untuk siapa pun.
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
