"use client";
import { useEffect, useState } from "react";

// One queue lane = one display job. Single source /api/exec/status —
// the only difference is the `lane` column: daily = recurring routine (no quota), card = new cards
// (capped by exec_daily_max). Two nav tabs use this component with a different lane,
// so the screen can never disagree with what hat-exec runs.

interface QCard { id: number; name: string; tier: string | null; quest_type: string | null; updated_at: string; lane?: string }
interface St {
  daily_max: number; done_today: number;
  queue: QCard[];
  current?: { id: number | null; card: string } | null;
}

export default function QueueLane({ lane, onCancelled }: { lane: "card" | "daily"; onCancelled?: () => void }) {
  const [st, setSt] = useState<St | null>(null);
  const [running, setRunning] = useState(false);
  const [runOut, setRunOut] = useState("");
  const isDaily = lane === "daily";

  const refresh = () => fetch("/api/exec/status").then((r) => r.json()).then((d) => d.ok && setSt(d)).catch(() => {});
  useEffect(() => {
    refresh();
    const t = setInterval(refresh, 10000);
    return () => clearInterval(t);
  }, []);

  // an empty lane from an old DB = new cards (same as COALESCE(queue,'card') in the route).
  const cards = (st?.queue ?? []).filter((c) => (c.lane === "daily") === isDaily);

  const runNow = async () => {
    setRunning(true);
    setRunOut("");
    try {
      const r = await fetch("/api/exec/run-now", { method: "POST" }).then((x) => x.json());
      setRunOut(r.output || "(sunyi)");
    } catch { setRunOut("failed to call run-now"); }
    setRunning(false);
    refresh();
  };

  const cancel = async (c: QCard) => {
    if (!confirm(isDaily
      ? `Stop ${c.name} from the daily routine?\nThe card is marked done — it does not return to Opportunities and will not run again.`
      : `Remove ${c.name} from the execution queue?\nThe card returns to Opportunities + goes back for re-analysis (F9).`)) return;
    const r = await fetch("/api/exec/research", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id: c.id, action: "cancel" }),
    }).then((x) => x.json());
    if (r.ok) { onCancelled?.(); refresh(); }
    else alert(r.error ?? "cancel failed");
  };

  return (
    <section className="rounded-2xl border border-line bg-panel p-4">
      <div className="mb-2 flex items-center justify-between gap-2">
        <h3 className="min-w-0 truncate text-xs font-semibold uppercase tracking-wider text-dim">
          {isDaily ? `🔁 Daily (${cards.length})` : `📦 New card queue (${cards.length})`}
        </h3>
        <button onClick={runNow} disabled={running} title="hat-exec processes both lanes in one pass"
          className="shrink-0 rounded-lg border border-signal/50 bg-signal/10 px-3 py-2 min-h-9 text-[11px] font-semibold text-signal active:scale-95 disabled:opacity-50">
          {running ? "⏳ aa running…" : "▶ Run all lanes"}
        </button>
      </div>
      {runOut && (
        <pre className="mb-2 max-h-32 overflow-auto whitespace-pre-wrap rounded-lg border border-line bg-base p-2 font-mono text-[10px] text-dim">{runOut}</pre>
      )}
      {cards.length === 0 ? (
        <p className="py-2 text-xs text-dim">
          {isDaily
            ? "Empty — no recurring ACC card yet. A card lands here automatically after its first successful run."
            : "Empty — ACC a card in the Opportunities tab (the 🚀 Auto button)."}
        </p>
      ) : (
        <ul className="space-y-1.5">
          {cards.map((c, i) => {
            const isCur = Boolean(st?.current) && (st!.current!.id === c.id || st!.current!.card === c.name);
            return (
              <li key={c.id}
                className={`flex items-center gap-2 rounded-xl px-3 py-2 text-xs ${isCur ? "q-cur border border-signal/50 bg-signal/10" : "fade-up bg-panel2"}`}
                style={isCur ? undefined : { animationDelay: `${i * 60}ms` }}>
                <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${isCur ? "bg-signal live-pulse" : "bg-signal/50"}`} />
                <span className="min-w-0 flex-1 truncate font-medium">{c.name}</span>
                {isCur && <span className="shrink-0 rounded bg-signal/20 px-1.5 py-0.5 text-[9px] font-bold uppercase tracking-wide text-signal">running</span>}
                {c.tier && <span className="shrink-0 text-[10px] text-dim">tier {c.tier}</span>}
                <button onClick={() => cancel(c)}
                  className="ml-1 inline-flex min-h-9 min-w-9 shrink-0 items-center justify-center px-1 text-[11px] text-alert/80 hover:text-alert">✕ cancel</button>
              </li>
            );
          })}
        </ul>
      )}
      <p className="mt-2 text-[10px] leading-relaxed text-dim">
        {isDaily
          ? <>🔁 daily = recurring routine, <b>no limit</b> per day. The run button processes both lanes.</>
          : <>📦 new cards are limited by the daily quota ({st?.done_today ?? 0}/{st?.daily_max ?? 0} terpakai). The run button processes both lanes.</>}
      </p>
    </section>
  );
}
