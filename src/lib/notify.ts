// Notif Telegram tier S/A — K9 reuse bot lama. Pesan mandiri, ≤4096 char.

const API = "https://api.telegram.org";

// parse_mode HTML — field dari pesan grup mentah WAJIB di-escape, kalau tidak
// sendMessage 400 dan notif S/A hilang SENYAP (sendTelegram catch → false).
function esc(s: string): string {
  return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

export function notifyConfigured(): boolean {
  return Boolean(process.env.TELEGRAM_BOT_TOKEN && process.env.TELEGRAM_CHAT_ID);
}

export async function sendTelegram(text: string, chatOverride?: number): Promise<boolean> {
  const token = process.env.TELEGRAM_BOT_TOKEN ?? "";
  // chatOverride = DM owner (balasan gate/kill) — tanpa thread, karena DM bukan forum.
  const chat = chatOverride ? String(chatOverride) : (process.env.TELEGRAM_CHAT_ID ?? "");
  const thread = chatOverride ? "" : (process.env.TELEGRAM_THREAD_ID ?? ""); // grup forum: topik tujuan notif
  if (!token || !chat) return false;
  try {
    const r = await fetch(`${API}/bot${token}/sendMessage`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        chat_id: chat,
        text: text.slice(0, 4000),
        parse_mode: "HTML",
        link_preview_options: { is_disabled: false },
        ...(thread ? { message_thread_id: Number(thread) } : {}),
      }),
      signal: AbortSignal.timeout(15000),
    });
    if (!r.ok) {
      const body = await r.text().catch(() => "");
      console.warn(`[notify] tg ${r.status} chat=${chat} thread=${thread ?? "-"} :: ${body.slice(0, 200)}`);
      return false;
    }
    return true;
  } catch (e) {
    console.warn(`[notify] gagal kirim chat=${chat}: ${(e as Error).message}`);
    return false;
  }
}

export function cardMessage(m: {
  name: string;
  tier: string;
  quest_type: string;
  link: string;
  links: string[];
  body: string;
  chat: string;
}): string {
  const links = m.links
    .filter((u) => u !== m.link)
    .slice(0, 5)
    .map((u) => `• ${esc(u)}`)
    .join("\n");
  const excerpt = m.body.replace(/https?:\/\/\S+/g, "").replace(/\s+/g, " ").trim().slice(0, 500);
  return (
    `<b>🔔 PELUANG TIER ${esc(m.tier)} — ${esc(m.name)}</b>\n` +
    `Tipe: ${esc(m.quest_type)} · Sumber: ${esc(m.chat)}\n` +
    `🔗 ${esc(m.link)}` +
    (links ? `\n${links}` : "") +
    (excerpt ? `\n\n<i>${esc(excerpt)}</i>` : "")
  );
}
