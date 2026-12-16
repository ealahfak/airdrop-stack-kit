// Helper murni untuk halaman detail kartu (tanpa React, mudah diuji).
// Semua nilai dari DB dianggap DATA: anchor hanya untuk skema http(s).

export interface BodyPart { kind: "text" | "url"; v: string }

export function clampN(raw: unknown, max = 10, def = 3): number {
  const n = Number(raw);
  if (!Number.isFinite(n) || n <= 0) return def;
  return Math.min(Math.floor(n), max);
}

/** Link pesan Telegram. Username → t.me/<chat>/<id>; id numerik → t.me/c/<tanpa -100>/<id>. */
export function tgMessageLink(chat: string | null | undefined, msgId: number | null | undefined): string {
  const c = String(chat ?? "").trim();
  const id = Number(msgId ?? 0);
  if (!c || !id) return "";
  if (/^-?\d+$/.test(c)) {
    const internal = c.replace(/^-100/, "").replace(/^-/, "");
    return internal ? `https://t.me/c/${internal}/${id}` : "";
  }
  if (!/^[A-Za-z][A-Za-z0-9_]{3,}$/.test(c)) return "";
  return `https://t.me/${c}/${id}`;
}

/** Link grup publik. Grup numerik/privat → "" (butuh login, jangan janjikan). */
export function tgGroupLink(chat: string | null | undefined): string {
  const c = String(chat ?? "").trim();
  if (!c || !/^[A-Za-z][A-Za-z0-9_]{3,}$/.test(c)) return "";
  return `https://t.me/${c}`;
}

/** Pecah body jadi teks + URL. Hanya http(s) yang jadi URL; tanda baca ekor dipindah ke teks. */
export function splitBodyLinks(body: string | null | undefined): BodyPart[] {
  const src = String(body ?? "");
  if (!src) return [];
  const out: BodyPart[] = [];
  const re = /https?:\/\/[^\s<>"')\]]+/gi;
  let last = 0;
  for (const m of src.matchAll(re)) {
    const start = m.index ?? 0;
    if (start > last) out.push({ kind: "text", v: src.slice(last, start) });
    let url = m[0];
    let tail = "";
    while (url && ".,;:!?)]}".includes(url[url.length - 1])) {
      tail = url[url.length - 1] + tail;
      url = url.slice(0, -1);
    }
    out.push({ kind: "url", v: url });
    if (tail) out.push({ kind: "text", v: tail });
    last = start + m[0].length;
  }
  if (last < src.length) out.push({ kind: "text", v: src.slice(last) });
  return out;
}

/** Host pendek untuk label tautan; fallback potongan teks. */
export function shortHost(url: string, fallback = 24): string {
  // Label pendek HARUS kelihatan dipotong (ellipsis) — tanpa itu, "…and-u"
  // terbaca seperti URL utuh padahal terklip (temuan audit visual 3 Des).
  const clip = (s: string, n: number) => (s.length > n ? s.slice(0, n - 1) + "…" : s);
  try {
    const u = new URL(url);
    const path = u.pathname === "/" ? "" : u.pathname;
    return clip(u.hostname.replace(/^www\./, "") + path, fallback + 12);
  } catch {
    return clip(String(url), fallback);
  }
}
