"use client";
import { useEffect, useState } from "react";

// Tab AA Daily — kartu ber-ulang yang dikerjakan AA (daily: true + cooldown_hours).
// Beda dari tab Agent: Agent = antrean eksekusi (kartu acc apa pun), di sini hanya
// kartu yang memang berulang, dan tiap kartu menampilkan daftar task project-nya.

interface Task { id: number; title: string; freq: string; kind: string | null; last_done_date: string | null }
interface Card {
  id: number; name: string; status: string; tier: string | null; quest_type: string | null;
  outcome: string | null; updated_at: string; cooldown_h: number; template: string | null;
  project_id: number | null; project_name: string | null; last_done: string | null;
  due_in_h: number; due_at: string | null; tasks: Task[]; daily_at: string | null;
}

const FREQ_ICON: Record<string, string> = { daily: "⏱", weekly: "🗓", once: "1×" };

export default function AaDailyTab() {
  const [cards, setCards] = useState<Card[] | null>(null);

  useEffect(() => {
    fetch("/api/aa-daily").then((r) => r.json()).then((d) => setCards(d.cards ?? [])).catch(() => setCards([]));
  }, []);

  if (!cards) return <div className="enter mt-16 text-center text-sm text-dim">manggil kartu harian…</div>;
  if (!cards.length)
    return (
      <div className="enter mt-16 text-center text-sm text-dim">
        belum ada kartu harian. Template dengan <code>daily: true</code> yang kartunya ACC akan muncul di sini.
      </div>
    );

  return (
    <div className="enter space-y-3">
      <div className="rounded-xl border border-line bg-panel px-4 py-2.5 text-xs text-dim">
        {cards.length} kartu berulang · dikerjakan AA lewat cron <b className="text-ink">hat-exec</b> (cek tiap 15 menit, jalan sesuai cooldown)
      </div>

      {cards.map((c) => (
        <div key={c.id} className="rounded-xl border border-line bg-panel p-4">
          <div className="flex items-start justify-between gap-2">
            <div className="min-w-0">
              <div className="truncate text-sm font-semibold text-ink">#{c.id} {c.name}</div>
              <div className="mt-0.5 text-xs text-dim">
                {c.project_name ? `project: ${c.project_name}` : "⚠️ belum tertaut project"}
                {c.quest_type ? ` · ${c.quest_type}` : ""}{c.tier ? ` · ${c.tier}` : ""}
              </div>
            </div>
            <span className={`shrink-0 rounded px-1.5 py-0.5 text-[11px] font-semibold ${c.status === "acc" ? "bg-moss/15 text-moss" : "bg-panel2 text-dim"}`}>
              {c.status}
            </span>
          </div>

          <div className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-xs text-dim">
            <span>⏳ {c.daily_at ? `jadwal ${c.daily_at} WIB` : `cooldown ${c.cooldown_h}j`}</span>
            {c.due_in_h > 0 ? <span className="text-signal">tunggu {c.due_in_h}j lagi</span> : <span className="text-moss">siap jalan tick berikutnya</span>}
            {c.last_done && (
              <span>
                terakhir{" "}
                {new Date(
                  Date.parse(
                    String(c.last_done).includes("T")
                      ? String(c.last_done)
                      : String(c.last_done).replace(" ", "T") + "Z",
                  ) + 7 * 3600_000,
                )
                  .toISOString()
                  .slice(0, 16)
                  .replace("T", " ")}{" "}
                WIB
              </span>
            )}
          </div>

          {c.outcome && <div className="mt-1 text-xs text-dim">hasil: {c.outcome}</div>}
          {c.template && <div className="mt-1 truncate text-[11px] text-dim">template: {c.template}</div>}

          <div className="mt-3 border-t border-line pt-2">
            <div className="text-[11px] font-semibold uppercase tracking-wide text-dim">task ({c.tasks.length})</div>
            {c.tasks.length ? (
              <ul className="mt-1 space-y-1">
                {c.tasks.map((t) => (
                  <li key={t.id} className="flex items-start gap-2 text-xs text-ink">
                    <span className="shrink-0">{FREQ_ICON[t.freq] ?? "•"}</span>
                    <span className="min-w-0 flex-1">{t.title}</span>
                    <span className="shrink-0 text-dim">{t.kind === "cron" ? "cron" : t.last_done_date ?? "—"}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <div className="mt-1 text-xs text-alert">belum ada task — tambah task harian supaya project ikut tampil di Garapan</div>
            )}
          </div>
        </div>
      ))}
    </div>
  );
}
