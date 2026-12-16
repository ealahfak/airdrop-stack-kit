import { TelegramClient } from "teleproto";
import { StringSession } from "teleproto/sessions";
import crypto from "crypto";
import fs from "fs";
import path from "path";
import db from "./db";
import { RETENSI_MS } from "./retensi";

// Port ramping dari v1 tgUser.ts — v2 cuma archive whitelist → tabel messages.
// Nol OCR/foto pending, nol deep scan, nol topic fetch (fitur v1 yang mati).

const API_ID = Number(process.env.TG_API_ID ?? 0);
const API_HASH = process.env.TG_API_HASH ?? "";

// Sesi Telethon = kredensial: disimpan terenkripsi di data/tg-session.enc (0600),
// bukan plaintext di tabel settings (audit 16 Des, P0 #9). Kunci = sha256(CRON_TOKEN),
// jadi tidak ada secret baru yang perlu di-backup — CRON_TOKEN wajib ada.
const SESSION_FILE = path.join(process.cwd(), "data", "tg-session.enc");

function sessionKey(): Buffer {
  const secret = (process.env.CRON_TOKEN ?? "").trim();
  if (!secret) throw new Error("CRON_TOKEN kosong — sesi userbot terenkripsi butuh CRON_TOKEN di .env.local");
  return crypto.createHash("sha256").update(secret).digest();
}

function readSessionFile(): string | null {
  try {
    const buf = fs.readFileSync(SESSION_FILE);
    const iv = buf.subarray(0, 12);
    const tag = buf.subarray(12, 28);
    const body = buf.subarray(28);
    const d = crypto.createDecipheriv("aes-256-gcm", sessionKey(), iv);
    d.setAuthTag(tag);
    return Buffer.concat([d.update(body), d.final()]).toString("utf8");
  } catch {
    return null;
  }
}

function writeSessionFile(session: string): void {
  const iv = crypto.randomBytes(12);
  const c = crypto.createCipheriv("aes-256-gcm", sessionKey(), iv);
  const body = Buffer.concat([c.update(session, "utf8"), c.final()]);
  fs.mkdirSync(path.dirname(SESSION_FILE), { recursive: true, mode: 0o700 });
  fs.writeFileSync(SESSION_FILE, Buffer.concat([iv, c.getAuthTag(), body]), { mode: 0o600 });
  fs.chmodSync(SESSION_FILE, 0o600);
}

export function userbotConfigured(): boolean {
  return Boolean(API_ID && API_HASH);
}

function loadSession(): { session: StringSession; saved: string | null } {
  let saved = readSessionFile();
  if (!saved) {
    // Migrasi baris lama (plaintext di settings) → file terenkripsi, sekali.
    const row = db.prepare("SELECT value FROM settings WHERE key = 'tg_user_session'").get() as
      | { value: string }
      | undefined;
    if (row?.value) {
      saved = row.value;
      try {
        writeSessionFile(saved);
        db.prepare("DELETE FROM settings WHERE key = 'tg_user_session'").run();
      } catch {
        // CRON_TOKEN belum ada: biarkan baris lama supaya sesi tidak hilang.
      }
    }
  }
  return { session: new StringSession(saved ?? ""), saved };
}

export async function makeClient(): Promise<{ client: TelegramClient; hadSession: boolean } | null> {
  if (!userbotConfigured()) return null;
  const { session, saved } = loadSession();
  const client = new TelegramClient(session, API_ID, API_HASH, {
    connectionRetries: 3,
    requestRetries: 3,
  });
  await client.connect();
  const hadSession = Boolean(saved) && (await client.isUserAuthorized());
  return { client, hadSession };
}

export function saveSession(client: TelegramClient): void {
  const s = client.session.save() as unknown as string;
  writeSessionFile(String(s));
}

export function deleteSession(): void {
  try {
    fs.unlinkSync(SESSION_FILE);
  } catch {
    // sudah tidak ada
  }
  db.prepare("DELETE FROM settings WHERE key = 'tg_user_session'").run();
}

export function getMonitoredChats(): Set<string> {
  const rows = db.prepare("SELECT key FROM settings WHERE key LIKE 'monitored_chat:%'").all() as Array<{ key: string }>;
  return new Set(rows.map((r) => r.key.slice("monitored_chat:".length).toLowerCase()));
}

export interface TgMessage {
  chat: string;
  chatTitle: string;
  id: number;
  text: string;
  date: Date;
  link: string;
  urls: string[];
  reactions: number;
  replies: number;
}

/** URL yang tidak kelihatan di teks: "buat tautan" (text_link), mention, atau preview.
 *  Terukur 9 Des: 17/79 pesan yang gugur gate "tanpa URL" punya URL di sini. */
export function urlsOfMessage(m: unknown): string[] {
  const out: string[] = [];
  const msg = m as { message?: string; entities?: Array<{ url?: string; className?: string; offset?: number; length?: number }>; media?: { webpage?: { url?: string }; webPage?: { url?: string } } };
  const text = msg?.message ?? "";
  for (const e of msg?.entities ?? []) {
    if (typeof e?.url === "string" && e.url) { out.push(e.url); continue; }
    if (/MessageEntity(Url|TextUrl)/.test(String(e?.className ?? ""))) {
      const s = text.substr(e.offset ?? 0, e.length ?? 0);
      if (/^https?:\/\//i.test(s)) out.push(s);
    }
  }
  const wp = msg?.media?.webpage ?? msg?.media?.webPage;
  if (wp?.url) out.push(String(wp.url));
  return [...new Set(out.filter((u) => /^https?:\/\//i.test(u)))];
}

interface ChatEntity {
  username?: string;
  title?: string;
  id?: unknown;
}

/** Poll semua chat whitelist → arsip messages (UNIQUE chat+msg_id) → balikin pesan.
 *  deep=true: tarik history panjang per chat (scan arsip awal — v1 deep scan). */
export async function pollChats(limitPerChat = 500, deep = false): Promise<{
  messages: TgMessage[];
  newCount: number;
  sessionLost: boolean;
  error?: string;
}> {
  const made = await makeClient();
  if (!made) return { messages: [], newCount: 0, sessionLost: false, error: "userbot belum dikonfig (TG_API_ID/HASH)" };
  const { client, hadSession } = made;
  if (!hadSession) {
    await client.destroy();
    // P1-7b: bedakan "belum pernah login" vs "sesi mati". Dulu dua-duanya balik
    // {sessionLost:false, error:undefined} → poll melaporkan sehat padahal nol pesan.
    const saved = loadSession().saved;
    return saved
      ? { messages: [], newCount: 0, sessionLost: true, error: "sesi userbot mati / tak diotorisasi — login ulang" }
      : { messages: [], newCount: 0, sessionLost: false, error: "userbot belum login (nol sesi tersimpan)" };
  }
  const monitored = getMonitoredChats();
  const messages: TgMessage[] = [];
  let newCount = 0;
  try {
    const dialogs = await client.getDialogs({ limit: 1000 });
    for (const d of dialogs) {
      const entity = d.entity as ChatEntity;
      const username = entity?.username;
      const chatKey = username ? username.toLowerCase() : entity?.id != null ? String(entity.id) : null;
      if (!chatKey || !monitored.has(chatKey)) continue;
      try {
        const msgs = await client.getMessages(d.entity, { limit: deep ? 400 : limitPerChat });
        for (const m of msgs) {
          const text = (m.message ?? "").trim();
          if (!text) continue; // v2: nol OCR — pesan foto tanpa teks di-skip
          const link = username ? `https://t.me/${username}/${m.id}` : `https://t.me/c/${entity.id}/${m.id}`;
          const urls = urlsOfMessage(m);
          const raw = m as unknown as {
            reactions?: { results?: Array<{ count?: number }> };
            replies?: { replies?: number };
          };
          const reactions = raw.reactions?.results?.reduce((n, r) => n + (r.count ?? 0), 0) ?? 0;
          const replies = raw.replies?.replies ?? 0;
          const date = m.date ? new Date(m.date * 1000) : new Date();
          // F0-A (30 Nov): kebijakan retensi K4 = 7 hari. Baris di luar window
          // TIDAK ditulis sama sekali. Dulu poll (limit 20) untuk chat < 20 pesan
          // selalu menarik SELURUH riwayat dan menanam ulang baris yang baru saja
          // dipangkas retensi → retensi tidak pernah konvergen.
          if (date.getTime() < Date.now() - RETENSI_MS) continue;
          // Counter jujur: ON CONFLICT DO UPDATE juga balik changes=1, jadi dulu
          // 191 pesan lama dilaporkan "baru" tiap poll. Cek eksistensi dulu.
          const seen = db
            .prepare("SELECT 1 FROM messages WHERE chat=? AND msg_id=?")
            .get(chatKey, m.id);
          // `date` sengaja TIDAK di-update saat konflik: tanggal milik Telegram dan
          // tidak pernah berubah, jadi menulisnya ulang cuma membuka jalan baris
          // hidup kembali di luar kebijakan retensi.
          db.prepare(
            "INSERT INTO messages (chat, msg_id, text, date, reactions, replies, links) VALUES (?,?,?,?,?,?,?) " +
              "ON CONFLICT(chat, msg_id) DO UPDATE SET reactions=excluded.reactions, replies=excluded.replies, links=excluded.links",
          ).run(chatKey, m.id, text, date.toISOString(), reactions, replies, urls.length ? JSON.stringify(urls) : null);
          if (!seen) newCount++;
          messages.push({ chat: chatKey, chatTitle: entity?.title ?? username ?? chatKey, id: m.id, text, date, link, urls, reactions, replies });
        }
      } catch {
        // chat tak terbaca — skip
      }
    }
    return { messages, newCount, sessionLost: false };
  } catch (e) {
    return { messages, newCount, sessionLost: false, error: String(e).slice(0, 200) };
  } finally {
    await client.destroy();
  }
}
