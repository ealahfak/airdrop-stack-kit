/** Relative time — port of v1 format.ts. */
export function timeAgo(s: string): string {
  const d = new Date(s.includes("T") ? s : s.replace(" ", "T"));
  if (isNaN(d.getTime())) return s;
  const mnt = Math.floor((Date.now() - d.getTime()) / 60_000);
  if (mnt < 1) return "just now";
  if (mnt < 60) return `${mnt} min ago`;
  const jam = Math.floor(mnt / 60);
  if (jam < 24) return `${jam} hrs ago`;
  const hari = Math.floor(jam / 24);
  if (hari === 1) return "yesterday";
  if (hari < 7) return `${hari} days ago`;
  return d.toLocaleDateString("en-GB", { day: "numeric", month: "short" });
}

/** Safe URL for <a href> — only http/https passes. Source = group messages (not trustworthy). */
export function safeHref(url: string | null | undefined): string {
  const u = (url ?? "").trim();
  if (!u) return "#";
  return /^https?:\/\//i.test(u) ? u : `https://${u}`;
}
