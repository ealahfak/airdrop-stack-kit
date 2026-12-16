/** Verifikasi Telegram WebApp initData (HMAC-SHA256 bot token).
 *  Dipakai buat SIDIK JARI akun (binding cookie login) — BUKAN bypass auth:
 *  tanpa cookie valid, initData sendirian nggak ngasih akses. */



/** Verifikasi initData Telegram WebApp (HMAC-SHA256 token bot).
 *  Token opsional — default TELEGRAM_BOT_TOKEN; host publik pakai token bot
 *  publik (TELEGRAM_PUBLIC_BOT_TOKEN) biar initData dari bot lain ditolak. */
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
  // Anti-replay (2 Des): initData tanpa batas umur = string yang bocor sekali
  // berlaku selamanya. Telegram selalu mengirim auth_date (unix detik).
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

/** Gate akun: HANYA user id ini yang boleh lewat jalur initData.
 *  Kosong = jalur initData mati total (fail-closed) — bukan "semua boleh". */
export function allowedTelegramId(): string | null {
  const v = (process.env.TELEGRAM_ALLOWED_ID ?? "").trim();
  return v || null;
}

