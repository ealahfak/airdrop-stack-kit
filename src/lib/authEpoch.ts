import fs from "fs";
import path from "path";

/**
 * Epoch sesi — satu angka acak di `data/auth-epoch`.
 *
 * Kenapa: cookie `at_auth` umurnya 30 hari dan dulu nol cara mencabutnya
 * selain mengganti APP_PIN (yang berarti edit env + restart). Sekarang token
 * = sha256(`at:<pin>:<epoch>`), jadi menulis epoch baru = SEMUA cookie lama
 * mati seketika, PIN tidak berubah.
 *
 * Kompatibilitas: file belum ada = token bentuk lama sha256(`at:<pin>`).
 * Cookie yang sudah terpasang sebelum fitur ini tetap sah sampai revoke
 * pertama — deploy tidak memaksa login ulang.
 *
 * TANPA cache (2 Des): versi pertama meng-cache epoch 1 detik. Proxy dan
 * route handler ternyata modul terpisah, jadi cache di satu modul tidak
 * terlihat modul lain → setelah revoke, login menerbitkan token bentuk LAMA
 * sementara proxy sudah menuntut bentuk BARU (cookie sah langsung 307).
 * Baca file 17 byte per request jauh lebih murah daripada bug itu.
 */
const FILE = path.join(process.cwd(), "data", "auth-epoch");

export function readEpoch(): string {
  try {
    return fs.readFileSync(FILE, "utf8").trim();
  } catch {
    return ""; // belum pernah revoke
  }
}

/** Tulis epoch baru (atomik: tmp + rename). Mengembalikan nilai baru. */
export function rotateEpoch(): string {
  const v = crypto.randomUUID().replace(/-/g, "").slice(0, 16);
  fs.mkdirSync(path.dirname(FILE), { recursive: true });
  const tmp = `${FILE}.tmp-${process.pid}-${Date.now()}`;
  fs.writeFileSync(tmp, v + "\n", { mode: 0o600 });
  fs.renameSync(tmp, FILE);
  return v;
}

/** Token cookie yang sah untuk PIN saat ini. Satu-satunya sumber derivasi. */
export async function authToken(pin: string): Promise<string> {
  const epoch = readEpoch();
  const msg = epoch ? `at:${pin}:${epoch}` : `at:${pin}`;
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(msg));
  return Array.from(new Uint8Array(digest.slice(0, 16)))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}
