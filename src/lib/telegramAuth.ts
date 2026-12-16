/** Verify Telegram WebApp initData (HMAC-SHA256 bot token).
 *  Used as the account FINGERPRINT (login cookie binding) — NOT an auth bypass:
 *  without a valid cookie, initData alone grants no access. */



/** Verify Telegram WebApp initData (HMAC-SHA256 bot token).
 *  Token optional — defaults to TELEGRAM_BOT_TOKEN; a public host uses the public
 *  bot token (TELEGRAM_PUBLIC_BOT_TOKEN) so initData from other bots is rejected. */
export async function verifyTelegramInitData(
  initData: string,
  botToken?: string,
  maxAgeSeconds = 86400,
): Promise<{ ok: boolean; userId: string | null }> {
  const token = botToken ?? process.env.TELEGRAM_BOT_TOKEN;
  if (!token) return { ok: false, userId: null };
  const params = new URLSearchParams(initData);
  const hash = params.get("hash");
  if (!hash) return { ok: false, userId: null };
  params.delete("hash");
  const dcs = [...params.entries()].map(([k, v]) => `${k}=${v}`).sort().join("\n");
  const enc = new TextEncoder();
  const secret = await crypto.subtle.importKey(
    "raw",
    enc.encode("WebAppData"),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"],
  );
  const keyBytes = new Uint8Array(await crypto.subtle.sign("HMAC", secret, enc.encode(token)));
  const dataKey = await crypto.subtle.importKey(
    "raw",
    keyBytes,
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"],
  );
  const sig = await crypto.subtle.sign("HMAC", dataKey, enc.encode(dcs));
  const hex = [...new Uint8Array(sig)].map((b) => b.toString(16).padStart(2, "0")).join("");
  if (hex !== hash) return { ok: false, userId: null };
  // Anti-replay (2 Dec): initData with no age limit = a string that leaks once
  // and stays valid forever. Telegram always sends auth_date (unix seconds).
  const authDate = Number(params.get("auth_date"));
  if (!Number.isFinite(authDate) || authDate <= 0) return { ok: false, userId: null };
  const age = Math.floor(Date.now() / 1000) - authDate;
  if (maxAgeSeconds > 0 && (age > maxAgeSeconds || age < -300)) return { ok: false, userId: null };
  let userId: string | null = null;
  try {
    const user = JSON.parse(params.get("user") ?? "{}") as { id?: number };
    if (typeof user.id === "number") userId = String(user.id);
  } catch {
    /* user field rusak — initData tetap valid, userId null */
  }
  return { ok: true, userId };
}

/** Account gate: ONLY these user ids may use the initData path.
 *  Empty = the initData path is completely dead (fail-closed) — not "everyone allowed". */
export function allowedTelegramId(): string | null {
  const v = (process.env.TELEGRAM_ALLOWED_ID ?? "").trim();
  return v || null;
}

