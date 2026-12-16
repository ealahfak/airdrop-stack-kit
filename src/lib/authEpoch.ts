import fs from "fs";
import path from "path";

/**
 * Session epoch — one random number in `data/auth-epoch`.
 *
 * Why: the `at_auth` cookie lives 30 days and there used to be no way to revoke it
 * short of changing APP_PIN (which means editing env + restarting). The token is
 * now sha256(`at:<pin>:<epoch>`), so writing a new epoch = EVERY old cookie
 * dies instantly, with the PIN unchanged.
 *
 * Compatibility: no file yet = the old token form sha256(`at:<pin>`).
 * Cookies already installed before this feature stay valid until the first
 * revoke — a deploy does not force a re-login.
 *
 * NO cache (2 Dec): the first version cached the epoch for 1 second. The proxy and
 * route handlers turned out to be separate modules, so a cache in one module is not
 * visible to the other → after a revoke, login issued the OLD token form
 * while the proxy already demanded the NEW one (a valid cookie got an instant 307).
 * Reading a 17-byte file per request is far cheaper than that bug.
 */
const FILE = path.join(process.cwd(), "data", "auth-epoch");

export function readEpoch(): string {
  try {
    return fs.readFileSync(FILE, "utf8").trim();
  } catch {
    return ""; // never revoked yet
  }
}

/** Write a new epoch (atomic: tmp + rename). Returns the new value. */
export function rotateEpoch(): string {
  const v = crypto.randomUUID().replace(/-/g, "").slice(0, 16);
  fs.mkdirSync(path.dirname(FILE), { recursive: true });
  const tmp = `${FILE}.tmp-${process.pid}-${Date.now()}`;
  fs.writeFileSync(tmp, v + "\n", { mode: 0o600 });
  fs.renameSync(tmp, FILE);
  return v;
}

/** The valid cookie token for the current PIN. The single derivation source. */
export async function authToken(pin: string): Promise<string> {
  const epoch = readEpoch();
  const msg = epoch ? `at:${pin}:${epoch}` : `at:${pin}`;
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(msg));
  return Array.from(new Uint8Array(digest.slice(0, 16)))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}
