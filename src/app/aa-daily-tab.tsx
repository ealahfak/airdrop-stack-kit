"use client";
import { useEffect, useState } from "react";

// AA Daily tab — recurring cards AA works (daily: true + cooldown_hours).
// Different from the Agent tab: Agent = the execution queue (any acc card), here only
// genuinely recurring cards, and each card shows its project's task list.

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

  if (!cards) return <div className="enter mt-16 text-center text-sm text-dim">loading daily cards…</div>;
  if (!cards.length)
    return (
      <div className="enter mt-16 text-center text-sm text-dim">
        no daily cards yet. Templates with <code>daily: true</code> whose cards are ACC-ed will show up here.
      </div>
    );

  return (
    <div className="enter space-y-3">
      <div className="rounded-xl border border-line bg-panel px-4 py-2.5 text-xs text-dim">
        {cards.length} recurring cards · worked by AA through the cron <b className="text-ink">hat-exec</b> (checks every 15 minutes, runs on its cooldown)
      </div>

      {cards.map((c) => (
        <div key={c.id} className="rounded-xl border border-line bg-panel p-4">
          <div className="flex items-start justify-between gap-2">
            <div className="min-w-0">
              <div className="truncate text-sm font-semibold text-ink">#{c.id} {c.name}</div>
              <div className="mt-0.5 text-xs text-dim">
                {c.project_name ? `project: ${c.project_name}` : "⚠️ not linked to a project yet"}
                {c.quest_type ? ` · ${c.quest_type}` : ""}{c.tier ? ` · ${c.tier}` : ""}
              </div>
            </div>
            <span className={`shrink-0 rounded px-1.5 py-0.5 text-[11px] font-semibold ${c.status === "acc" ? "bg-moss/15 text-moss" : "bg-panel2 text-dim"}`}>
              {c.status}
            </span>
          </div>

          <div className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-xs text-dim">
            <span>⏳ {c.daily_at ? `schedule ${c.daily_at} WIB` : `cooldown ${c.cooldown_h}j`}</span>
            {c.due_in_h > 0 ? <span className="text-signal">wait {c.due_in_h}h more</span> : <span className="text-moss">ready for the next tick</span>}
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
              <div className="mt-1 text-xs text-alert">no task yet — add a daily task so the project shows up in Jobs</div>
            )}
          </div>
        </div>
      ))}
    </div>
  );
}
