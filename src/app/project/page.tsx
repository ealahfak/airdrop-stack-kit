"use client";
import { todayWIB, taskDone } from "@/lib/day";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import Heatmap from "@/components/ui/Heatmap";
import { safeHref, timeAgo } from "@/lib/format";

interface Task {
  id: number; title: string; freq: string; link: string | null; chain: string | null;
  last_done_date: string | null; auto_today?: number | null;
}
interface Enrichment { funding?: string; tokenomics?: string; founder?: string; investor?: string; tge_hint?: string }
interface Project {
  id: number; name: string; url: string | null; category: string; status: string;
  reff: string | null; notes: string | null; opp_id: number | null; enrichment: string | null;
  tasks: Task[]; done_ratio: string; done_pct: number; all_done: boolean;
  active_days?: string[]; streak?: number; bucket?: string;
}
// Record of "what was used/filled in" — built by the server (/api/projects/detail).
interface EvRun { id: string; at: string | null; status: string; verdict: string | null; reason: string | null; steps: number; template: string | null }
interface EvStep { seq: number; verb: string | null; label: string | null; ok: number | null; detail: string | null; note?: string }
interface Evidence {
  identity: string;
  socials: Array<{ platform: string; handle: string }>;
  emails: string[];
  evm: string | null;
  runs: EvRun[];
  steps: EvStep[];
  checkins: Array<{ day: string; status: string }>;
  gas: Array<{ chain: string; amount: string }>;
  proof: { file: string | null; verdict: string | null; text: string | null } | null;
}
const CATS_LIST = ["airdrop", "testnet", "mainnet", "quest", "node", "nft", "waitlist", "bounty", "social", "other"];
const BUCKET_LABEL: Record<string, string> = { harian: "⏱ daily", sekali: "1× once", fase: "🧭 phase", selesai: "✓ done", arsip: "📦 archive" };
const short = (v: string, n = 6) => (v.length > n * 2 + 1 ? `${v.slice(0, n)}…${v.slice(-4)}` : v);
interface QuestSet { day: string; quests_json: string; source: string | null; fetched_at: string; quests: Array<Record<string, unknown>> }
interface CronTask extends Task { auto_today?: number | null }
interface CronEvent { cron_name: string; day: string; status: string; detail: string | null; created_at: string }

export default function ProjectDetail() {
  const router = useRouter();
  const [p, setP] = useState<Project | null>(null);
  const [notFound, setNotFound] = useState(false);
  const [notes, setNotes] = useState("");
  const [notesDirty, setNotesDirty] = useState(false);
  const [taskDraft, setTaskDraft] = useState<{ title: string; freq: string } | null>(null);
  const [questSets, setQuestSets] = useState<QuestSet[]>([]);
  const [openDays, setOpenDays] = useState<Set<string>>(new Set());
  const [cronTasks, setCronTasks] = useState<CronTask[]>([]);
  const [cronEvents, setCronEvents] = useState<CronEvent[]>([]);
  const [ev, setEv] = useState<Evidence | null>(null);
  const [dTab, setDTab] = useState<"checklist" | "cron">("checklist");

  const id = Number(typeof window !== "undefined" ? new URLSearchParams(window.location.search).get("id") : 0);
  const load = () => {
    fetch(`/api/projects/detail?id=${id}`)
      .then((r) => r.json())
      .then((d) => {
        if (!d.project) return setNotFound(true);
        setP(d.project);
        setNotes(d.project.notes ?? "");
        setQuestSets(d.quest_sets ?? []);
        setCronTasks(d.cron_tasks ?? []);
        setCronEvents(d.cron_events ?? []);
        setEv(d.evidence ?? null);
      })
      .catch(() => setNotFound(true));
  };
  useEffect(load, []);

  const post = async (url: string, body: unknown, method = "POST") => {
    const r = await fetch(url, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (!r.ok) return false;
    return true;
  };

  if (notFound) return <div className="min-h-dvh bg-base p-6 text-ink"><p className="text-sm text-dim">Project not found. <a href="/" className="text-link">← back</a></p></div>;
  if (!p) return <div className="min-h-dvh bg-base p-6 text-dim text-sm">memuat…</div>;
  const today = todayWIB();

  let enr: Enrichment | null = null;
  try { enr = JSON.parse(p.enrichment ?? "null") as Enrichment; } catch { /* empty */ }

  // split misi (once) vs rutin (daily) — port v1 poin 3
  const onceTasks = p.tasks.filter((t) => t.freq === "once");
  const dailyTasks = p.tasks.filter((t) => t.freq !== "once");
  const doneOnce = onceTasks.filter((t) => t.last_done_date).length;
  const oncePct = onceTasks.length ? Math.round((doneOnce / onceTasks.length) * 100) : 0;

  const taskRow = (t: Task) => {
    const doneAuto = Boolean(t.auto_today);
    const done = taskDone(t.freq, t.last_done_date, today) || doneAuto;
    return (
      <li key={t.id} className="flex items-center gap-2.5 rounded-lg px-2 py-1.5 text-[13px] hover:bg-panel2">
        <button onClick={() => post(`/api/tasks/toggle`, { id: t.id }).then(load)} className="flex min-h-11 min-w-0 flex-1 items-center gap-2.5 text-left">
          <span className={`flex h-4 w-4 shrink-0 items-center justify-center rounded border text-[10px] ${done ? "border-moss bg-moss text-base" : "border-dim/60"}`}>{done ? (doneAuto ? "⚡" : "✓") : ""}</span>
          <span className={`min-w-0 flex-1 truncate ${done ? "text-dim line-through" : ""}`}>{t.title}</span>
          {t.freq === "once" && <span className="shrink-0 font-mono text-[10px] text-tier-a">1×</span>}
          {t.freq === "weekly" && <span className="shrink-0 font-mono text-[10px] text-dim">7d</span>}
        </button>
        {t.link && <a href={safeHref(t.link)} target="_blank" rel="noreferrer" onClick={(e) => e.stopPropagation()} className="shrink-0 text-link" title={t.link}>↗</a>}
        <button onClick={async () => { if (await fetch(`/api/tasks/${t.id}`, { method: "DELETE" }).then((x) => x.json())) load(); }} className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg text-[13px] text-alert hover:bg-alert/10">🗑</button>
      </li>
    );
  };

  return (
    <div className="min-h-dvh bg-base text-ink">
      <header className="sticky top-0 z-20 border-b border-line bg-base/90 px-4 py-3 backdrop-blur">
        <div className="mx-auto flex max-w-xl items-center gap-3">
          <button onClick={() => router.push("/")} className="flex h-9 w-9 items-center justify-center rounded-lg text-dim hover:bg-panel2 hover:text-ink">←</button>
          <h1 className="flex-1 truncate text-[15px] font-semibold">{p.name}</h1>
          <span className="font-mono text-[10px] uppercase text-dim">{p.category}</span>
        </div>
        {/* detail tabs: Checklist | Cron (N cron) — cron tasks moved here */}
        {cronTasks.length > 0 && (
          <div className="mx-auto mt-1 flex max-w-xl gap-1 px-4">
            {(["checklist", "cron"] as const).map((t) => (
              <button key={t} onClick={() => setDTab(t)}
                className={`flex-1 rounded-lg py-2 min-h-9 text-xs transition-colors ${dTab === t ? "bg-panel2 font-semibold text-ink" : "text-dim"}`}>
                {t === "checklist" ? "Checklist" : `Cron (${cronTasks.length})`}
              </button>
            ))}
          </div>
        )}
      </header>

      <main className="mx-auto max-w-xl space-y-4 px-4 py-4 pb-28">
        {dTab === "cron" ? (
          /* ═══ CRON TAB — the actual cron state of this project ═══ */
          <>
            <section className="enter rounded-xl border border-line bg-panel p-4">
              <h2 className="mb-2 text-sm font-semibold">Cron tasks ({cronTasks.length})</h2>
              <ul className="space-y-1.5">
                {cronTasks.map((t) => {
                  const doneAuto = Boolean(t.auto_today);
                  return (
                    <li key={t.id} className="flex items-center gap-2.5 rounded-lg px-2 py-1.5 text-[13px] hover:bg-panel2">
                      <span className={`flex h-4 w-4 shrink-0 items-center justify-center rounded border text-[10px] ${doneAuto ? "border-moss bg-moss text-base" : "border-dim/60"}`}>{doneAuto ? "⚡" : ""}</span>
                      <span className={`min-w-0 flex-1 truncate ${doneAuto ? "text-dim line-through" : ""}`}>{t.title}</span>
                    </li>
                  );
                })}
              </ul>
            </section>
            <section className="enter rounded-xl border border-line bg-panel p-4">
              <h2 className="mb-2 text-sm font-semibold">Log status (30 terakhir)</h2>
              <p className="mb-2 text-xs text-dim">✅ ok = diam · ❌ fail = merah + notif di kartu sampai ok berikutnya.</p>
              <ul className="space-y-1">
                {cronEvents.length === 0 && <li className="text-xs text-dim">No events yet — cron logs appear once the runner sends a status (ok/fail).</li>}
                {cronEvents.map((e, i) => (
                  <li key={i} className="flex items-start gap-2 rounded-lg px-2 py-1.5 text-xs">
                    <span className={e.status === "ok" ? "text-moss" : "text-alert"}>{e.status === "ok" ? "✅" : "❌"}</span>
                    <span className="min-w-0 flex-1">
                      <span className="font-mono">{e.cron_name}</span>
                      {e.detail && <span className="block truncate text-dim" title={e.detail ?? ""}>{e.detail}</span>}
                    </span>
                    <span className="shrink-0 font-mono text-[10px] text-dim">{e.day}</span>
                  </li>
                ))}
              </ul>
            </section>
          </>
        ) : (
        <>
        {/* meta */}
        <section className="enter rounded-xl border border-line bg-panel p-4 text-sm">
          {p.url && <p>🌐 <a href={safeHref(p.url)} target="_blank" rel="noreferrer" className="text-link underline decoration-link/40">{p.url}</a></p>}
          {p.reff && <p className="mt-1.5 font-mono text-xs">🎟️ <span className="text-link">{p.reff}</span></p>}
          <p className="mt-1.5 font-mono text-[11px] text-dim">
            {p.done_ratio} hari ini · status: {p.status}
            {Number(p.streak) > 0 && <span className="ml-1.5 font-bold text-warn">×{p.streak}h</span>}
          </p>
          {/* Card label = bucket + type; "daily testnet" = these two chips at once.
              The type can be changed here (e.g. to airdrop) — the vocabulary is limited by the server. */}
          <div className="mt-2 flex flex-wrap items-center gap-1.5 font-mono text-[10px] uppercase tracking-wider">
            <span aria-hidden>🏷</span>
            <span className="rounded border border-signal/40 bg-signal/10 px-1.5 py-0.5 text-signal">
              {BUCKET_LABEL[p.bucket ?? ""] ?? p.bucket ?? "—"}
            </span>
            <span className="rounded border border-line bg-base px-1.5 py-0.5 text-dim">{p.category || "other"}</span>
            <select value={p.category || "other"} aria-label="change type"
              onChange={async (e) => {
                const v = e.target.value;
                if (!(await post("/api/projects", { id: p.id, action: "category", text: v }))) return;
                setP((x) => (x ? { ...x, category: v } : x));
              }}
              className="ml-auto rounded border border-line bg-base px-1.5 py-1 text-[10px] normal-case text-dim">
              {CATS_LIST.map((c) => <option key={c} value={c}>{c}</option>)}
            </select>
          </div>
        </section>

        {/* heatmap konsistensi (port v1 D1) */}
        {p.active_days && p.active_days.length > 0 && (
          <section className="enter flex flex-wrap items-center justify-between gap-3 rounded-xl border border-line bg-panel p-4">
            <Heatmap days={p.active_days} weeks={26} cell={7} />
            <span className="shrink-0 font-mono text-[11px] text-dim">{p.active_days.length} hari aktif</span>
          </section>
        )}

        {/* ═══ Results & data used (10 Dec) ═══
            Source: exec_runs/exec_steps (tracker) + identities/socials/emails/
            checkins/spend (airdrop-agent DB). None of this used to show,
            the operator had to open the workspace folder / DB by hand. */}
        {ev && (
          <section className="enter rounded-xl border border-line bg-panel p-4">
            <h2 className="mb-2 text-sm font-semibold">🧾 Results &amp; data used</h2>
            <div className="space-y-1.5 text-xs">
              <p><span className="text-dim">Identitas </span><span className="font-mono">{ev.identity}</span></p>
              {ev.evm && (
                <p className="flex flex-wrap items-center gap-1.5">
                  <span className="text-dim">Wallet</span>
                  <span className="font-mono" title={ev.evm}>{short(ev.evm, 8)}</span>
                  <button onClick={() => navigator.clipboard.writeText(ev.evm ?? "").then(() => alert("address copied"))}
                    className="text-[10px] text-link">copy</button>
                </p>
              )}
              {ev.socials.length > 0 && (
                <p className="flex flex-wrap items-baseline gap-x-2">
                  <span className="text-dim">Sosial</span>
                  {ev.socials.map((s) => <span key={s.platform} className="font-mono">{s.platform} {s.handle}</span>)}
                </p>
              )}
              {ev.emails.length > 0 && (
                <p><span className="text-dim">Email </span><span className="font-mono">{ev.emails.join(", ")}</span></p>
              )}
              {ev.runs.length > 0 && (
                <div>
                  <p className="text-dim">Eksekusi</p>
                  <ul className="mt-1 space-y-0.5">
                    {ev.runs.map((r) => (
                      <li key={r.id} className="flex items-center gap-2 font-mono text-[11px]">
                        <span className={r.status === "done" ? "text-moss" : r.status === "running" ? "text-signal" : "text-alert"}>
                          {r.status === "done" ? "✅" : r.status === "running" ? "⏳" : "❌"}
                        </span>
                        <span className="shrink-0 text-dim">{r.at ? timeAgo(r.at) : "?"}</span>
                        <span className="truncate">{r.verdict ?? r.status}</span>
                        <span className="ml-auto shrink-0 text-dim">{r.steps} langkah</span>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              {ev.steps.length > 0 && (
                <details>
                  <summary className="cursor-pointer text-[11px] text-link">langkah terakhir ({ev.steps.length})</summary>
                  <ul className="mt-1 space-y-0.5 font-mono text-[10px]">
                    {ev.steps.slice(0, 14).map((s) => (
                      <li key={s.seq} className="flex gap-1.5">
                        <span className={s.ok ? "text-moss" : "text-dim"}>{s.ok ? "✓" : "·"}</span>
                        <span className="shrink-0 text-dim">{s.verb}</span>
                        <span className="truncate">{s.note ? short(s.note, 8) : s.label || ""}</span>
                      </li>
                    ))}
                  </ul>
                </details>
              )}
              {ev.checkins.length > 0 && (
                <p className="flex flex-wrap items-baseline gap-x-1.5">
                  <span className="text-dim">Checkin</span>
                  {ev.checkins.slice(0, 4).map((c) => (
                    <span key={c.day} className={`font-mono ${c.status === "ok" ? "text-moss" : "text-alert"}`}>{c.day.slice(5)} {c.status}</span>
                  ))}
                </p>
              )}
              {ev.gas.length > 0 && (
                <p><span className="text-dim">Gas 30h </span><span className="font-mono">{ev.gas.map((g) => `${g.amount} ${g.chain.toUpperCase()}`).join(" · ")}</span></p>
              )}
              {ev.proof?.file && (
                <div>
                  <p className="text-dim">Bukti{ev.proof.verdict ? ` · ${ev.proof.verdict}` : ""}</p>
                  <a href={`/api/exec/proof/${ev.proof.file}`} target="_blank" rel="noreferrer">
                    {/* eslint-disable-next-line @next/next/no-img-element */}
                    <img src={`/api/exec/proof/${ev.proof.file}`} alt="bukti eksekusi"
                      className="mt-1 max-h-56 w-auto rounded-lg border border-line" />
                  </a>
                </div>
              )}
              {ev.proof?.text && (
                <pre className="max-h-24 overflow-auto whitespace-pre-wrap rounded-lg bg-base p-2 font-mono text-[10px] text-dim">{ev.proof.text.slice(0, 400)}</pre>
              )}
            </div>
          </section>
        )}

        {/* project info from enrichment (v1 port D2) — hidden when the LLM honestly returned all empty */}
        {enr && Object.values(enr).some((v) => v && v.trim()) && (
          <section className="enter rounded-xl border border-line bg-panel p-4">
            <h2 className="mb-2 font-mono text-[10px] font-semibold uppercase tracking-widest text-dim">Info project (riset LLM — verifikasi sendiri)</h2>
            <div className="grid grid-cols-[80px_1fr] gap-x-3 gap-y-1 text-xs">
              {enr.founder && <><span className="text-dim">Founder</span><span>{enr.founder}</span></>}
              {enr.funding && <><span className="text-dim">Funding</span><span>{enr.funding}</span></>}
              {enr.investor && <><span className="text-dim">Investor</span><span>{enr.investor}</span></>}
              {enr.tge_hint && <><span className="text-dim">TGE hint</span><span>{enr.tge_hint}</span></>}
              {enr.tokenomics && <><span className="text-dim">Tokenomics</span><span className="min-w-0 break-words">{enr.tokenomics}</span></>}
              {p.url && <><span className="text-dim">Check X</span><a className="text-link hover:underline" href={`https://x.com/search?q=${encodeURIComponent(`"${p.name}" funding raised`)}&f=live`} target="_blank" rel="noreferrer">verifikasi klaim ↗</a></>}
            </div>
          </section>
        )}

        {/* rotating quests (v1 port + operator request: STACKED HISTORY + 🔽🔼 taps) */}
        {questSets.length > 0 && (
          <section className="enter rounded-xl border border-line bg-panel p-4">
            <h2 className="mb-1 text-sm font-semibold">Quest rotasi</h2>
            <p className="mb-3 text-xs text-dim">Original quests from the server (verbatim). History stacks up — tap 🔽 to open, 🔼 to close.</p>
            <ul className="space-y-1.5">
              {questSets.map((qs, idx) => {
                const doneN = qs.quests.filter((q) => q.done).length;
                const open = openDays.has(qs.day) || idx === 0; // today is expanded by default
                return (
                  <li key={qs.day} className="rounded-lg border border-line bg-base">
                    <button onClick={() => setOpenDays((s) => {
                      const n = new Set(s);
                      if (n.has(qs.day) && idx !== 0) n.delete(qs.day); else n.add(qs.day);
                      return n;
                    })} className="flex w-full items-center gap-2 px-3 py-2 text-left text-[13px]">
                      <span className="font-mono text-xs">{qs.day}</span>
                      <span className={`font-mono text-[11px] ${doneN === qs.quests.length ? "text-moss" : "text-warn"}`}>{doneN}/{qs.quests.length} ✓</span>
                      <span className="ml-auto shrink-0 text-dim">{open ? "🔼" : "🔽"}</span>
                    </button>
                    {open && (
                      <div className="flex flex-wrap gap-1.5 px-3 pb-2.5">
                        {qs.quests.map((q, i) => (
                          <span key={i} className={`rounded border px-2 py-0.5 font-mono text-[10px] ${q.done ? "border-moss/50 bg-moss/10 text-moss" : "border-line text-dim"}`}>
                            {q.done ? "✓" : "○"} {String(q.key ?? "?").replace(/^daily:|^game:|^social:/, "")}
                          </span>
                        ))}
                      </div>
                    )}
                  </li>
                );
              })}
            </ul>
          </section>
        )}

        {/* one-off missions (v1 port D3) */}
        {onceTasks.length > 0 && (
          <section className="enter rounded-xl border border-line bg-panel p-4">
            <h2 className="mb-2 text-sm font-semibold">Misi <span className="text-xs text-dim">({doneOnce}/{onceTasks.length})</span></h2>
            <div className="mb-2 h-1 overflow-hidden rounded-full border border-line/60 bg-base">
              <div className="h-full rounded-full transition-all duration-500" style={{ width: `${oncePct}%`, background: oncePct === 100 ? "var(--color-moss)" : "var(--color-signal)" }} />
            </div>
            <ul className="space-y-1.5">{onceTasks.map((t) => taskRow(t))}</ul>
          </section>
        )}

        {/* tasks (rutin) */}
        <section className="enter rounded-xl border border-line bg-panel p-4">
          <h2 className="mb-2 text-sm font-semibold">Rutin {dailyTasks.length > 0 && <span className="text-xs text-dim">({p.done_ratio} hari ini)</span>}</h2>
          <ul className="space-y-1.5">
            {dailyTasks.map((t) => taskRow(t))}
            {p.tasks.length === 0 && <li className="text-xs text-dim">No tasks yet.</li>}
          </ul>
          {taskDraft ? (
            <div className="mt-2 flex gap-2">
              <input autoFocus value={taskDraft.title} onChange={(e) => setTaskDraft({ ...taskDraft, title: e.target.value })}
                onKeyDown={async (e) => {
                  if (e.key === "Escape") setTaskDraft(null);
                  if (e.key === "Enter" && taskDraft.title.trim()) {
                    if (await post("/api/projects", { project_id: p.id, title: taskDraft.title, freq: taskDraft.freq })) { setTaskDraft(null); load(); }
                  }
                }}
                placeholder="Task — Enter saves"
                className="flex-1 rounded-lg border border-line bg-base px-3 py-1.5 text-sm outline-none focus:border-signal/60" />
              <select value={taskDraft.freq} onChange={(e) => setTaskDraft({ ...taskDraft, freq: e.target.value })} className="rounded-lg border border-line bg-panel px-2 text-xs">
                <option value="daily">daily</option><option value="weekly">weekly</option><option value="once">once</option>
              </select>
            </div>
          ) : (
            <button onClick={() => setTaskDraft({ title: "", freq: "daily" })} className="tap mt-2 text-xs text-dim hover:text-link">+ task</button>
          )}
        </section>

        {/* notes bebas */}
        <section className="enter rounded-xl border border-line bg-panel p-4">
          <div className="mb-2 flex items-center justify-between">
            <h2 className="text-sm font-semibold">Notes</h2>
            {notesDirty && (
              <button onClick={async () => { if (await post("/api/projects", { id: p.id, action: "notes", text: notes })) { setNotesDirty(false); } }}
                className="rounded-lg bg-signal px-3 py-1 text-[11px] font-semibold text-base active:scale-95">Save</button>
            )}
          </div>
          <textarea value={notes} onChange={(e) => { setNotes(e.target.value); setNotesDirty(true); }} rows={5}
            placeholder="Strategy, wallet addresses used, fine detail…"
            className="w-full resize-none rounded-lg border border-line bg-base px-3 py-2 text-sm outline-none focus:border-signal/60" />
        </section>

        {/* aksi */}
        <section className="enter flex gap-2">
          <button onClick={async () => { if (await post("/api/projects", { id: p.id, action: "done" })) router.push("/"); }} className="flex-1 rounded-lg bg-moss py-2 text-sm font-semibold text-base active:scale-95">Mark done</button>
          <button onClick={async () => { if (await post("/api/projects", { id: p.id, action: "arsip" })) router.push("/"); }} className="flex-1 rounded-lg border border-line py-2 text-sm text-dim active:scale-95">Arsipkan</button>
        </section>
        </>
        )}
      </main>
    </div>
  );
}
