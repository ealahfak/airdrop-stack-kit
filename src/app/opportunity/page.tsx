"use client";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { splitBodyLinks, shortHost, tgMessageLink } from "@/lib/cardDetail";

interface Opp {
  id: number; name: string; tier: string; quest_type: string; chat: string;
  links_json: string; body: string; outcome: string | null; reward: string | null;
  created_at: string; status: string; tg_msg_id: number | null;
}
interface Source {
  chat: string; msg_id: number | null; in_archive: boolean; date: string | null;
  reactions: number | null; replies: number | null; message_link: string; group_link: string;
}
interface CtxMsg { msg_id: number; date: string; text: string; reactions: number; is_target: boolean }
interface Verdict { verdict?: string; template?: string | null; checks?: Record<string, { ok: boolean; why?: string }> }
interface RunStep { seq: number; at: string | null; verb: string | null; label: string | null; ok: number | null; detail: string | null }
interface RunInfo { id: string; status: string; verdict: string | null; reason: string | null; started_at: string | null; ended_at: string | null; steps?: number }

const fmt = (iso?: string | null) => {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("id-ID", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" });
};

/** One card's detail — all card data lives here; the Opportunities list stays lean. */
export default function OppDetail() {
  const router = useRouter();
  const [o, setO] = useState<Opp | null>(null);
  const [src, setSrc] = useState<Source | null>(null);
  const [verdict, setVerdict] = useState<Verdict | null>(null);
  const [notFound, setNotFound] = useState(false);
  const [copied, setCopied] = useState("");
  const [ctx, setCtx] = useState<CtxMsg[] | null>(null);
  const [ctxNote, setCtxNote] = useState("");
  const [nCtx, setNCtx] = useState(3);
  const [hasMore, setHasMore] = useState(false);
  const [busyCtx, setBusyCtx] = useState(false);
  const [runInfo, setRunInfo] = useState<{ run: RunInfo; steps: RunStep[] } | null>(null);

  const sayCopy = (what: string) => { setCopied(what); setTimeout(() => setCopied(""), 1800); };

  const id = Number(typeof window !== "undefined" ? new URLSearchParams(window.location.search).get("id") : 0);

  useEffect(() => {
    fetch(`/api/opportunities/${id}`)
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then((d) => { setO(d.card); setSrc(d.source ?? null); setVerdict(d.verdict ?? null); })
      .catch(() => setNotFound(true));
  }, []);

  const loadCtx = async (n: number) => {
    setBusyCtx(true);
    try {
      const r = await fetch(`/api/opportunities/${id}/context?n=${n}`).then((x) => x.json());
      setCtx(Array.isArray(r.messages) ? r.messages : []);
      setCtxNote(r.reason ?? "");
      setHasMore(Boolean(r.has_more));
      setNCtx(n);
    } catch {
      setCtx([]); setCtxNote("failed to load context");
    }
    setBusyCtx(false);
  };
  useEffect(() => { if (o) void loadCtx(3); }, [o]);
  useEffect(() => {
    if (!o) return;
    fetch(`/api/exec/runs?card=${o.id}`).then((r) => r.json())
      .then((d) => setRunInfo(d.run ? { run: d.run as RunInfo, steps: (d.steps ?? []) as RunStep[] } : null))
      .catch(() => setRunInfo(null));
  }, [o]);

  if (notFound) return <div className="min-h-dvh bg-base p-6 text-sm text-dim">Card not found. <a href="/" className="text-link">← back</a></div>;
  if (!o) return <div className="min-h-dvh bg-base p-6 text-sm text-dim">memuat…</div>;

  const links: string[] = (() => { try { return JSON.parse(o.links_json ?? "[]"); } catch { return []; } })();
  const body = o.body?.trim() ?? "";
  const srcDate = src?.date ?? o.created_at;
  const tierCls = o.tier === "S" ? "border-tier-s/50 text-tier-s" : o.tier === "A" ? "border-tier-a/50 text-tier-a" : o.tier === "B" ? "border-tier-b/50 text-tier-b" : "border-line text-dim";

  return (
    <div className="min-h-dvh bg-base text-ink">
      <header className="sticky top-0 z-20 border-b border-line bg-base/90 px-4 py-3 backdrop-blur">
        <div className="mx-auto flex max-w-xl items-center gap-3">
          <button onClick={() => router.push("/")} className="tap text-dim hover:text-ink">←</button>
          <h1 className="flex-1 truncate text-[15px] font-semibold">{o.name}</h1>
          <span className={`rounded border px-1.5 py-0.5 font-mono text-[10px] font-bold ${tierCls}`}>{o.tier}</span>
        </div>
      </header>

      <main className="mx-auto max-w-xl space-y-4 px-4 py-4">
        {/* 1. Sumber */}
        <section className="enter rounded-xl border border-line bg-panel p-4">
          <h2 className="mb-2 text-sm font-semibold">📣 Sumber</h2>
          <p className="font-mono text-[11px] text-dim">
            {src?.chat || o.chat} · message #{src?.msg_id ?? o.tg_msg_id ?? "-"} · {fmt(srcDate)}
            {src && !src.in_archive ? " · (archive row already trimmed)" : ""}
            {src?.reactions != null ? ` · ♥ ${src.reactions}` : ""}
            {src?.replies != null ? ` · 💬 ${src.replies}` : ""}
          </p>
          <div className="mt-3 flex flex-wrap gap-2">
            {src?.message_link ? (
              <a href={src.message_link} target="_blank" rel="noreferrer"
                className="inline-flex min-h-9 items-center rounded-lg border border-link/40 bg-link/10 px-3 text-[12px] text-link">
                Open message ↗
              </a>
            ) : <span className="text-[11px] text-dim">message link unavailable</span>}
            {src?.group_link ? (
              <a href={src.group_link} target="_blank" rel="noreferrer"
                className="inline-flex min-h-9 items-center rounded-lg border border-line px-3 text-[12px] text-dim">
                Open group ↗
              </a>
            ) : null}
          </div>
        </section>

        {/* 2. Work link */}
        <section className="enter rounded-xl border border-line bg-panel p-4">
          <h2 className="mb-2 text-sm font-semibold">Link kerja ({links.length})</h2>
          {links.length === 0 ? <p className="text-xs text-dim">Nol link.</p> : links.map((u, i) => (
            <a key={u} href={u} target="_blank" rel="noreferrer"
              className="mb-1.5 flex min-h-9 items-center gap-2 rounded-lg border border-line bg-base px-3 py-2.5 text-[13px] text-link active:scale-[0.99]">
              <span className="shrink-0">{i === 0 ? "⭐" : "🔗"}</span>
              <span className="min-w-0 flex-1 truncate">{shortHost(u, 34)}</span>
              {i === 0 && <span className="shrink-0 rounded bg-signal/15 px-1.5 py-0.5 text-[10px] font-bold text-signal">utama</span>}
              <button onClick={(e) => { e.preventDefault(); e.stopPropagation(); navigator.clipboard.writeText(u); sayCopy("URL"); }}
                className="shrink-0 rounded border border-line px-2 py-0.5 text-[10px] text-dim">copy</button>
            </a>
          ))}
        </section>

        {/* 3. Original instructions */}
        <section className="enter rounded-xl border border-line bg-panel p-4">
          <div className="mb-2 flex items-center justify-between">
            <h2 className="text-sm font-semibold">Original instructions</h2>
            <button onClick={() => { navigator.clipboard.writeText(body); sayCopy("teks"); }}
              className="tap rounded border border-line px-2 py-0.5 text-[10px] text-dim">copy text</button>
          </div>
          <p className="whitespace-pre-wrap break-words text-[13px] leading-relaxed text-ink/80">
            {body ? splitBodyLinks(body).map((p, i) => p.kind === "url" ? (
              <a key={i} href={p.v} target="_blank" rel="noreferrer"
                className="mx-0.5 inline-flex max-w-full items-center rounded bg-link/10 px-1.5 text-[12px] text-link underline decoration-link/40 underline-offset-2">
                {shortHost(p.v, 26)}
              </a>
            ) : <span key={i}>{p.v}</span>) : "—"}
          </p>
        </section>

        {/* 4. Konteks grup */}
        <section className="enter rounded-xl border border-line bg-panel p-4">
          <div className="mb-2 flex items-center justify-between gap-2">
            <h2 className="text-sm font-semibold">Konteks grup (±{nCtx})</h2>
            {ctx && ctx.length > 0 && (
              <button onClick={() => loadCtx(Math.min(10, nCtx + 2))} disabled={busyCtx || !hasMore}
                className="tap rounded border border-line px-2 py-1 text-[10px] text-dim disabled:opacity-40">
                {busyCtx ? "memuat…" : hasMore ? "load more" : "habis"}
              </button>
            )}
          </div>
          {ctx === null ? <p className="text-xs text-dim">memuat…</p>
            : ctx.length === 0 ? <p className="text-xs text-dim">{ctxNote || "context not retained (7-day retention)"}</p>
            : (
              <ul className="max-h-[45vh] space-y-1.5 overflow-y-auto pr-1">
                {ctx.map((m) => (
                  <li key={m.msg_id}
                    className={`rounded-lg border px-2.5 py-2 text-[12px] ${m.is_target ? "border-signal/60 bg-signal/5" : "border-line/70 bg-base/40"}`}>
                    <div className="mb-0.5 flex items-center gap-2 font-mono text-[10px] text-dim">
                      <span>{fmt(m.date)}</span>
                      <span>#{m.msg_id}</span>
                      {m.is_target && <span className="rounded bg-signal/15 px-1.5 text-signal">this card</span>}
                      {tgMessageLink(src?.chat ?? o.chat, m.msg_id) && (
                        <a className="ml-auto text-link" href={tgMessageLink(src?.chat ?? o.chat, m.msg_id)}
                          target="_blank" rel="noreferrer">↗</a>
                      )}
                    </div>
                    <p className="whitespace-pre-wrap break-words text-ink/80">{m.text.slice(0, 280)}{m.text.length > 280 ? "…" : ""}</p>
                  </li>
                ))}
              </ul>
            )}
        </section>

        {/* 5. Status & validasi */}
        <section className="enter rounded-xl border border-line bg-panel p-4">
          <h2 className="mb-2 text-sm font-semibold">Status & validasi</h2>
          <p className="text-[12px] text-dim">
            status: <span className="font-mono text-ink">{o.status}</span>
            {o.quest_type ? <> · {o.quest_type}</> : null}
            {o.created_at ? <> · masuk {fmt(o.created_at)}</> : null}
          </p>
          {verdict ? (
            <div className="mt-2 space-y-1">
              <p className="text-[12px]">verdict: <span className="font-mono">{verdict.verdict ?? "?"}</span>
                {verdict.template ? <span className="text-dim"> · {verdict.template}</span> : null}</p>
              <div className="flex flex-wrap gap-1.5">
                {Object.entries(verdict.checks ?? {}).map(([k, v]) => (
                  <span key={k} className={`rounded border px-1.5 py-0.5 text-[10px] ${v.ok ? "border-signal/40 text-signal" : "border-alert/40 text-alert"}`}
                    title={v.why ?? ""}>{v.ok ? "✓" : "✗"} {k}</span>
                ))}
              </div>
            </div>
          ) : <p className="mt-1 text-[11px] text-dim">not validated yet</p>}
        </section>

        {/* 6. AA activity — the actual steps of the last run (F4) */}
        {runInfo?.run && (
          <section className="enter rounded-xl border border-line bg-panel p-4">
            <h2 className="mb-2 text-sm font-semibold">Aktivitas AA</h2>
            <p className="mb-2 text-[11px] text-dim">
              run <span className="font-mono text-ink">{runInfo.run.id}</span> ·
              status <span className="font-mono text-ink">{runInfo.run.status}</span>
              {runInfo.run.verdict ? <> · {runInfo.run.verdict}</> : null}
              {runInfo.run.started_at ? <> · started {fmt(runInfo.run.started_at)}</> : null}
            </p>
            {runInfo.run.reason ? <p className="mb-2 text-[11px] text-alert/90">{runInfo.run.reason}</p> : null}
            {runInfo.steps.length === 0 ? (
              <p className="text-xs text-dim">no steps recorded yet</p>
            ) : (
              <ol className="max-h-[45vh] space-y-1 overflow-y-auto pr-1">
                {runInfo.steps.slice(-40).map((st) => (
                  <li key={st.seq} className="flex items-start gap-2 rounded-lg bg-base/40 px-2.5 py-1.5 text-[11px]">
                    <span className={st.ok === 0 ? "text-alert" : st.ok === 1 ? "text-signal" : "text-dim"}>
                      {st.ok === 1 ? "✓" : st.ok === 0 ? "✗" : "•"}
                    </span>
                    <span className="min-w-0 flex-1 break-words text-ink/80">{st.label ?? st.verb ?? "langkah"}</span>
                    <span className="shrink-0 font-mono text-[9px] text-dim">{st.at ? fmt(st.at) : ""}</span>
                  </li>
                ))}
              </ol>
            )}
          </section>
        )}

        {copied && <div className="fixed bottom-6 left-1/2 z-40 -translate-x-1/2"><div className="dialog-in rounded-full border border-line bg-panel2 px-4 py-2 text-xs">✅ {copied} tercopy</div></div>}

        <div className="pb-8">
          <button onClick={() => router.push("/")} className="w-full min-h-9 rounded-lg border border-line py-2 text-sm text-dim active:scale-95">← balik ke daftar</button>
        </div>
      </main>
    </div>
  );
}
