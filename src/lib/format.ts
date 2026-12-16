/** Waktu relatif bahasa Indonesia — port v1 format.ts. */
export function timeAgo(s: string): string {
  const d = new Date(s.includes("T") ? s : s.replace(" ", "T"));
  if (isNaN(d.getTime())) return s;
  const mnt = Math.floor((Date.now() - d.getTime()) / 60_000);
  if (mnt < 1) return "baru saja";
  if (mnt < 60) return `${mnt} mnt lalu`;
  const jam = Math.floor(mnt / 60);
  if (jam < 24) return `${jam} jam lalu`;
  const hari = Math.floor(jam / 24);
  if (hari === 1) return "kemarin";
  if (hari < 7) return `${hari} hari lalu`;
  return d.toLocaleDateString("id-ID", { day: "numeric", month: "short" });
}

/** URL aman buat <a href> — cuma http/https lolos. Sumber = pesan grup (nggak bisa dipercaya). */
export function safeHref(url: string | null | undefined): string {
  const u = (url ?? "").trim();
  if (!u) return "#";
  return /^https?:\/\//i.test(u) ? u : `https://${u}`;
}
