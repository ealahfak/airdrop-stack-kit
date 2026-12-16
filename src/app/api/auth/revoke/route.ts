import { NextResponse } from "next/server";
import { rotateEpoch } from "@/lib/authEpoch";

/**
 * POST /api/auth/revoke — revoke EVERY cookie session.
 *
 * Auth gate = proxy.ts (this route is not public), so only holders of a valid
 * cookie / whitelisted initData can call it. Effect: a new epoch is written,
 * every old `at_auth` cookie becomes invalid. The calling browser is logged out
 * too (its cookie is cleared in this response) — that is the point.
 */
export async function POST() {
  const epoch = rotateEpoch();
  const res = NextResponse.json({ ok: true, epoch });
  res.cookies.set("at_auth", "", { httpOnly: true, path: "/", maxAge: 0 });
  return res;
}
