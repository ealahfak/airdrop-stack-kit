import { NextResponse } from "next/server";
import { rotateEpoch } from "@/lib/authEpoch";

/**
 * POST /api/auth/revoke — cabut SEMUA sesi cookie.
 *
 * Gate auth = proxy.ts (route ini tidak publik), jadi hanya pemegang cookie
 * sah / initData whitelist yang bisa memanggilnya. Efek: epoch baru ditulis,
 * setiap cookie `at_auth` lama jadi tidak sah. Browser yang memanggil ikut
 * ter-logout (cookie-nya dihapus di respons ini) — itu memang tujuannya.
 */
export async function POST() {
  const epoch = rotateEpoch();
  const res = NextResponse.json({ ok: true, epoch });
  res.cookies.set("at_auth", "", { httpOnly: true, path: "/", maxAge: 0 });
  return res;
}
