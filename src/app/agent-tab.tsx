"use client";
import { useEffect, useRef, useState } from "react";

// Tab AGENT — layar kerja agent airdrop (F5a-preview): state hidup, antrean,
// aktivitas terakhir, hasil hari ini. Eksekusi sendiri ada di hat-exec (F5b).

interface Ev { id: number; at: string; kind: string; card: string | null; detail: string | null }
interface QCard { id: number; name: string; tier: string | null; quest_type: string | null; updated_at: string; lane?: string }
interface ExecStatus {
  state: "off" | "idle" | "working" | "parked";
  identity: string; daily_max: number; done_today: number;
  fail_streak: number; server_time: string; enabled: boolean;
  queue: QCard[]; results_today: Array<Record<string, unknown>>; events: Ev[];
  gates?: GateCard[];
  current?: { id: number | null; card: string; template: string | null; at: string; elapsed_s: number;
    run_id?: string | null; step?: string | null; step_ok?: number | null; step_at?: string | null } | null;
}
interface GateCard { id: number; kind: string; summary: string | null; created_at: string; age_min: number }
interface ValCheck { ok: boolean; why: string }
interface ValResult { id: number; verdict: "ready" | "blocked" | "no_template"; template: string | null; checks: Record<string, ValCheck>; ms: number; at: string }
interface ValCard { id: number; name: string; tier: string | null; links_json: string | null; quest_type: string | null; updated_at: string; validate: ValResult | null }
interface ValState { ok: boolean; busy: { state: "idle" | "running"; id?: number; name?: string; started_at?: string }; cards: ValCard[]; autopush: boolean }

const STATE_META: Record<ExecStatus["state"], { icon: string; label: string; cls: string }> = {
  off: { icon: "⏸", label: "Executor OFF", cls: "bg-panel2 text-dim" },
  idle: { icon: "🌿", label: "Siap — nunggu kartu ACC", cls: "bg-moss/15 text-moss" },
  working: { icon: "⚡", label: "LAGI BEKERJA", cls: "bg-signal/15 text-signal" },
  parked: { icon: "🅿️", label: "Parkir — gagal beruntun", cls: "bg-alert/15 text-alert" },
};

const KIND_ICON: Record<string, string> = {
  start: "▶️", step: "🔧", done: "✅", fail: "❌", gate: "🔐", park: "🅿️", kill: "🛑", notice: "💬",
};

/** Maskot agent — SVG inline, nol dependency. Tiga keadaan digerakkan CSS,
 *  bukan JS: idle (napas + kedip), kerja (antena pulse + mata geser). */
function AgentMascot({ working }: { working: boolean }) {
  return (
    <svg width="30" height="30" viewBox="0 0 32 32" aria-hidden
      className={`shrink-0 mascot ${working ? "mascot-work" : ""}`}>
      <g className="mascot-bob">
        <rect x="6" y="9.5" width="20" height="15" rx="5" fill="none" stroke="currentColor" strokeWidth="1.8" />
        <line x1="16" y1="5.5" x2="16" y2="9.5" stroke="currentColor" strokeWidth="1.8" />
        <circle className="mascot-antenna" cx="16" cy="4.4" r="1.9" fill="currentColor" />
        <g className="mascot-eyes">
          <circle cx="12.2" cy="16" r="1.7" fill="currentColor" />
          <circle cx="19.8" cy="16" r="1.7" fill="currentColor" />
        </g>
        <rect x="12.5" y="20.5" width="7" height="1.7" rx="0.85" fill="currentColor" opacity="0.55" />
      </g>
    </svg>
  );
}

/** Timer elapsed — komponen sendiri dengan state sendiri. Kalau tick 1 detik
 *  ditaruh di AgentTab, seluruh tab (285 baris) ikut re-render tiap detik. */
function Elapsed({ at }: { at: string }) {
  const calc = () => Math.max(0, Math.floor((Date.now() - Date.parse(at)) / 1000));
  const [s, setS] = useState(calc);
  useEffect(() => {
    setS(calc());
    const iv = setInterval(() => setS(calc()), 1000);
    return () => clearInterval(iv);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [at]);
  const m = Math.floor(s / 60);
  return <span className="tabular-nums">{m}:{String(s % 60).padStart(2, "0")}</span>;
}

function ago(iso: string): string {
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 60) return `${Math.floor(s)}d lalu`;
  if (s < 3600) return `${Math.floor(s / 60)}m lalu`;
  return `${Math.floor(s / 3600)}j lalu`;
}

// ModeBanner — status mode_state shared (standby|semi|auto|off), sama di tab
// Semi (sini) & Auto (agent-auto.tsx) & Setelan. Poll 5s, sinkron real-time.
function ModeBanner() {
  const [mode, setMode] = useState<"off" | "standby" | "semi" | "auto">("standby");
  useEffect(() => {
    const load = () => fetch("/api/aa/mode").then((r) => r.json()).then((j) => { if (j?.mode) setMode(j.mode); }).catch(() => {});
    load();
    const t = setInterval(load, 5000);
    return () => clearInterval(t);
  }, []);
  if (mode === "auto") {
    return (
      <div className="flex items-center gap-2 rounded-xl border border-signal/40 bg-signal/10 px-4 py-2.5 text-sm font-semibold text-signal">
        ⚡ Auto Pilot bekerja — Semi terkunci <span className="live-pulse ml-auto">●</span>
      </div>
    );
  }
  if (mode === "semi") {
    return (
      <div className="flex items-center gap-2 rounded-xl border border-moss/40 bg-moss/10 px-4 py-2.5 text-sm font-semibold text-moss">
        ~ Semi Auto bekerja — Auto terkunci
      </div>
    );
  }
  return (
    <div className="flex items-center gap-2 rounded-xl border border-line bg-panel px-4 py-2.5 text-sm font-semibold text-dim">
      🌿 Standby — tidak ada yang berjalan
    </div>
  );
}

export default function AgentTab() {
  const [st, setSt] = useState<ExecStatus | null>(null);
  const [pulse, setPulse] = useState(0);
  const [running, setRunning] = useState(false);
  const [runOut, setRunOut] = useState("");
  const [sub, setSub] = useState<"kerja" | "analisa">("kerja");
  const [res, setRes] = useState<{ items?: Array<Record<string, unknown>>; queue?: number[] } | null>(null);
  // H5: hanya hasil yang BARU muncul yang di-pop; render pertama tidak (semua akan menari).
  // Kenapa state, bukan ref: kelas harus dihitung SAAT render. Ref yang diisi di
  // useEffect membuat render berikutnya (dipicu tick 2 detik) sudah "melihat" id itu
  // dan kelasnya hilang sebelum sempat dilukis — terukur: pop = 0 walau item masuk.
  const seenDone = useRef<Set<string>>(new Set());
  const primed = useRef(false);
  const [freshDone, setFreshDone] = useState<string[]>([]);

  // H5: tandai semua hasil yang sudah pernah tampil supaya animasi pop hanya
  // untuk item baru — bukan seluruh daftar setiap kali poll 10 detik.
  useEffect(() => {
    if (!st) return;
    const ids = st.results_today.map((d) => String(d.id));
    const fresh = primed.current ? ids.filter((id) => !seenDone.current.has(id)) : [];
    for (const id of ids) seenDone.current.add(id);
    primed.current = true;
    if (fresh.length) {
      setFreshDone(fresh);
      const t = setTimeout(() => setFreshDone([]), 700);
      return () => clearTimeout(t);
    }
  }, [st]);

  const [val, setVal] = useState<ValState | null>(null);
  const [valBusy, setValBusy] = useState(false);
  const refreshVal = () => fetch("/api/exec/validate").then((r) => r.json()).then((d) => d.ok && setVal(d)).catch(() => {});
  const valPost = async (payload: Record<string, unknown>) => {
    const r = await fetch("/api/exec/validate", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) }).then((x) => x.json());
    if (r.error) { alert(r.error); return r; }
    setTimeout(refreshVal, 400);
    return r;
  };

  const refresh = () => fetch("/api/exec/status").then((r) => r.json()).then((d) => d.ok && setSt(d)).catch(() => {});

  useEffect(() => {
    const iv = setInterval(refresh, 10000); // hidup: poll 10 detik
    refresh();
    return () => clearInterval(iv);
  }, []);

  useEffect(() => { const iv = setInterval(() => setPulse((p) => p + 1), 2000); return () => clearInterval(iv); }, []);

  // Validasi: poll lebih rapat (5 detik) — begitu worker selesai, tombol harus
  // langsung hidup lagi tanpa operator refresh manual.
  useEffect(() => {
    refreshVal();
    const iv = setInterval(refreshVal, 5000);
    return () => clearInterval(iv);
  }, []);

  if (!st) return <div className="enter mt-16 text-center text-dim text-sm">manggil agent…</div>;
  // Tab Agent hanya lane kartu baru; lane daily punya menunya sendiri (⏱ Daily).
  const qCards = st.queue.filter((c) => c.lane !== "daily");
  const meta = STATE_META[st.state];
  const working = st.state === "working";

  return (
    <div className="enter space-y-4">
      {/* ModeBanner — status mode shared (sama dgn panel Auto & Setelan) */}
      <ModeBanner />
      {/* ===== PANEL STATE UTAMA ===== */}
      <section className={`relative overflow-hidden rounded-2xl border p-5 transition-colors ${working ? "border-signal/60 bg-signal/5" : "border-line bg-panel"}`}>
        {working && <div className="scanline" aria-hidden />}
        <div className="flex items-center gap-4">
          <div className={`flex h-14 w-14 shrink-0 items-center justify-center rounded-2xl text-3xl ${working ? "anim-work" : ""}`}
            data-pulse={pulse % 2}>
            <span className={working ? "state-spin inline-block" : ""}>{meta.icon}</span>
          </div>
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-[16px] font-bold tracking-tight text-ink">Agent Airdrop</h2>
              <span className={`whitespace-nowrap whitespace-nowrap rounded-full px-2.5 py-0.5 text-[10px] font-bold uppercase tracking-wider ${meta.cls} ${working ? "live-pulse" : ""}`}>
                {meta.label}
              </span>
            </div>
            <p className="mt-0.5 font-mono text-[11px] text-dim">
              🆔 {st.identity} · ✅ {st.done_today}/{st.daily_max} hari ini
              {st.fail_streak > 0 && <> · ⚠️ fail {st.fail_streak}x</>}
            </p>
          </div>
        </div>
        {/* progress bar harian */}
        <div className="mt-4 h-1.5 overflow-hidden rounded-full bg-panel2">
          <div className="h-full rounded-full bg-moss transition-all duration-700"
            style={{ width: `${Math.min(100, (st.done_today / Math.max(1, st.daily_max)) * 100)}%` }} />
        </div>
        {/* H2: strip "sedang mengerjakan" — dulu selama run (130 detik terukur) layar
            tidak menunjukkan apa pun, jadi operator tak bisa bedakan hidup vs nyangkut. */}
        {working && st.current && (
          <div className="mt-3 flex items-center gap-2.5 rounded-xl border border-signal/40 bg-signal/10 px-3 py-2">
            <AgentMascot working />
            <div className="min-w-0 flex-1">
              <p className="truncate text-[12px] font-semibold text-signal">
                sedang mengerjakan {st.current.card}
              </p>
              <p className="truncate font-mono text-[10px] text-dim">
                {st.current.step ?? st.current.template ?? "…"} · <Elapsed at={st.current.at} />
              </p>
            </div>
            <span className="typing shrink-0" aria-hidden><i /><i /><i /></span>
          </div>
        )}
      </section>

      {/* ===== ANTREAN (kartu ACC) ===== */}
      <section className="rounded-2xl border border-line bg-panel p-4">
        <div className="mb-2 flex items-center justify-between">
          <h3 className="text-xs font-semibold uppercase tracking-wider text-dim">📦 Antrean ({qCards.length} kartu baru)</h3>
          <button
            onClick={async () => {
              setRunning(true);
              setRunOut("");
              try {
                const r = await fetch("/api/exec/run-now", { method: "POST" }).then((x) => x.json());
                setRunOut(r.output || "(sunyi)");
              } catch { setRunOut("gagal memanggil run-now"); }
              setRunning(false);
            }}
            disabled={running}
            className="rounded-lg border border-signal/50 bg-signal/10 px-3 py-2 min-h-9 text-[11px] font-semibold text-signal active:scale-95 disabled:opacity-50">
            {running ? "⏳ aa jalan…" : "▶ Jalankan sekarang"}
          </button>
        </div>
        {runOut && (
          <pre className="mb-2 max-h-32 overflow-auto whitespace-pre-wrap rounded-lg border border-line bg-base p-2 font-mono text-[10px] text-dim">{runOut}</pre>
        )}
        {qCards.length === 0 ? (
          <p className="py-2 text-xs text-dim">Kosong — ACC kartu di tab Peluang (tombol 🚀 Auto).</p>
        ) : (
          <ul className="space-y-1.5">
            {qCards.map((c, i) => {
              const isCur = Boolean(st.current) && (st.current!.id === c.id || st.current!.card === c.name);
              return (
              <li key={c.id}
                className={`flex items-center gap-2 rounded-xl px-3 py-2 text-xs ${isCur ? "q-cur border border-signal/50 bg-signal/10" : "fade-up bg-panel2"}`}
                style={isCur ? undefined : { animationDelay: `${i * 60}ms` }}>
                <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${isCur ? "bg-signal live-pulse" : "bg-signal/50"}`} />
                <span className="min-w-0 flex-1 truncate font-medium">
                  {c.name}
                </span>
                {isCur && <span className="shrink-0 rounded bg-signal/20 px-1.5 py-0.5 text-[9px] font-bold uppercase tracking-wide text-signal">jalan</span>}
                {c.tier && <span className="shrink-0 text-[10px] text-dim">tier {c.tier}</span>}
                <button onClick={async () => {
                  if (!confirm(`Batalkan ${c.name} dari antrean eksekusi?\nKartu balik ke Peluang + masuk analisa ulang (F9).`)) return;
                  const r = await fetch("/api/exec/research", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id: c.id, action: "cancel" }) }).then((x) => x.json());
                  if (r.ok) { setSub("analisa"); fetch("/api/exec/research").then((x) => x.json()).then((d) => d.ok && setRes(d)).catch(() => {}); }
                  else alert(r.error ?? "gagal batal");
                }} className="ml-1 inline-flex min-h-9 min-w-9 shrink-0 items-center justify-center px-1 text-[11px] text-alert/80 hover:text-alert">✕ batal</button>
              </li>
              );
            })}
          </ul>
        )}
        <p className="mt-2 text-[10px] leading-relaxed text-dim">
          🔁 harian = rutin berulang, <b>tanpa batas</b> per hari. Kartu baru dibatasi kuota harian ({st.done_today}/{st.daily_max} terpakai).
        </p>
      </section>

      {/* ===== VALIDASI (V1) — kartu `valid` wajib lulus 4 cek sebelum antrean ===== */}
      <section className="rounded-2xl border border-line bg-panel p-4">
        <div className="mb-2 flex items-center justify-between">
          <h3 className="text-xs font-semibold uppercase tracking-wider text-dim">🧪 Validasi ({(val?.cards ?? []).length})</h3>
          <span className="text-[10px] text-dim">{val?.autopush ? "auto → antrean" : "manual → antrean"}</span>
        </div>
        <p className="mb-3 text-[11px] text-dim">🚀 Auto di Peluang menaruh kartu di sini dulu. Tekan Kerjakan: agent cek template + halaman + wallet. Lulus = tombol Masuk antrean hidup.</p>
        {val?.busy.state === "running" && (
          <div className="mb-2 flex items-center gap-2 rounded-xl border border-signal/40 bg-signal/10 px-3 py-2">
            <AgentMascot working />
            <div className="min-w-0 flex-1">
              <p className="truncate text-[12px] font-semibold text-signal">memvalidasi {val.busy.name ?? val.busy.id}</p>
              <p className="truncate font-mono text-[10px] text-dim">
                {val.busy.started_at ? <Elapsed at={val.busy.started_at} /> : "…"} · kartu lain terkunci
              </p>
            </div>
          </div>
        )}
        {!val || val.cards.length === 0 ? (
          <p className="py-2 text-xs text-dim">Kosong — tekan 🚀 Auto di kartu Peluang.</p>
        ) : (
          <ul className="space-y-2">
            {val.cards.map((c, i) => {
              const v = c.validate;
              const isRun = val.busy.state === "running" && val.busy.id === c.id;
              const locked = val.busy.state === "running";
              const ready = v?.verdict === "ready";
              return (
                <li key={c.id} className="fade-up rounded-xl bg-panel2 p-3 text-xs" style={{ animationDelay: `${i * 40}ms` }}>
                  <div className="flex items-center gap-2">
                    <b className="min-w-0 flex-1 truncate font-semibold">#{c.id} {c.name}</b>
                    {v?.verdict === "ready" && <span className="shrink-0 rounded-full bg-moss/10 px-2 py-0.5 text-[10px] text-moss">✅ ready</span>}
                    {v?.verdict === "blocked" && <span className="shrink-0 rounded-full bg-alert/10 px-2 py-0.5 text-[10px] text-alert">🚫 blocked</span>}
                    {v?.verdict === "no_template" && <span className="shrink-0 rounded-full bg-signal/10 px-2 py-0.5 text-[10px] text-signal">🧩 no template</span>}
                    {!v && <span className="shrink-0 rounded-full bg-panel px-2 py-0.5 text-[10px] text-dim">belum dicek</span>}
                  </div>
                  {v?.template && <p className="mt-1 font-mono text-[10px] text-dim">template: {v.template} · {v.ms}ms</p>}
                  {v && (
                    <ul className="mt-1 space-y-0.5">
                      {Object.entries(v.checks).map(([k, ch]) => (
                        <li key={k} className={`text-[10px] ${ch.ok ? "text-dim" : "text-alert/90"}`}>
                          {ch.ok ? "✓" : "✗"} {k}: {ch.why}
                        </li>
                      ))}
                    </ul>
                  )}
                  <div className="mt-2 flex gap-2">
                    <button
                      onClick={async () => { setValBusy(true); await valPost({ id: c.id, action: "run" }); setValBusy(false); }}
                      disabled={locked || valBusy}
                      className="min-h-9 rounded border border-signal/50 bg-signal/10 px-2.5 py-1.5 text-[10px] font-semibold text-signal active:scale-95 disabled:opacity-40">
                      {isRun ? "⏳ memeriksa…" : locked ? "🔒 terkunci" : "🛠 Kerjakan"}
                    </button>
                    {v?.verdict === "no_template" && (
                      <button
                        onClick={async () => { setValBusy(true); await valPost({ id: c.id, action: "build" }); setValBusy(false); }}
                        disabled={locked || valBusy}
                        className="min-h-9 rounded border border-violet-400/50 bg-violet-400/10 px-2.5 py-1.5 text-[10px] font-semibold text-violet-300 active:scale-95 disabled:opacity-40">
                        🤖 Buat template
                      </button>
                    )}
                    {v?.verdict === "blocked" && v?.template && (
                      <button
                        onClick={async () => { setValBusy(true); await valPost({ id: c.id, action: "build", rewrite: true }); setValBusy(false); }}
                        disabled={locked || valBusy}
                        className="min-h-9 rounded border border-violet-400/50 bg-violet-400/10 px-2.5 py-1.5 text-[10px] font-semibold text-violet-300 active:scale-95 disabled:opacity-40">
                        🔁 Rewrite
                      </button>
                    )}
                    <button
                      onClick={async () => { await valPost({ id: c.id, action: "promote" }); }}
                      disabled={!ready || locked}
                      className="min-h-9 rounded border border-moss/50 bg-moss/10 px-2.5 py-1.5 text-[10px] font-semibold text-moss active:scale-95 disabled:opacity-40">
                      Masuk antrean →
                    </button>
                    <button
                      onClick={async () => { if (confirm(`Batalkan ${c.name}? Kartu balik ke Peluang.`)) await valPost({ id: c.id, action: "cancel" }); }}
                      disabled={locked}
                      className="ml-auto rounded border border-alert/40 bg-alert/10 px-2.5 py-1.5 text-[10px] text-alert active:scale-95 disabled:opacity-40">
                      ✕
                    </button>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </section>

      {/* ===== KONTROL EXECUTOR (dipindah dari Setelan — F10c) ===== */}
      <section className="rounded-2xl border border-line bg-panel p-4">
        <div className="flex items-center justify-between">
          <h3 className="text-xs font-semibold uppercase tracking-wider text-dim">⚙️ Executor — airdrop agent</h3>
          <span className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${st.enabled ? "bg-moss/20 text-moss" : "bg-panel2 text-dim"}`}>
            {st.enabled ? "ON" : "OFF"}
          </span>
        </div>
        <p className="mb-3 mt-1 text-[11px] text-dim">Auto-dalam-batas: kartu ACC di Peluang → cocok template by domain → cron jalanin aa (maks {st.daily_max}/hari).</p>
        <button onClick={async () => {
          const v = st.enabled ? "0" : "1";
          const r = await fetch("/api/settings/llm", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ exec_enabled: v }) }).then((x) => x.json());
          if (r.ok !== false) { refresh(); }
        }} className={`rounded-lg px-4 py-2 text-xs font-semibold active:scale-95 ${st.enabled ? "border border-alert/60 text-alert" : "bg-signal text-base"}`}>
          {st.enabled ? "Matikan executor" : "Nyalakan executor"}
        </button>
      </section>

      {/* ===== GATE BUTUH APPROVAL (P0-2) — kode hanya lewat TG, web cuma ringkasan ===== */}
      {(st.gates ?? []).length > 0 ? (
        <section className="gate-pulse rounded-2xl border border-alert/50 bg-alert/5 p-4">
          <div className="flex items-center justify-between">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-alert">🔐 Butuh approval ({(st.gates ?? []).length})</h3>
            <span className="text-[10px] text-dim">executor nunggu</span>
          </div>
          <p className="mb-3 mt-1 text-[11px] text-dim">Kode approval hanya dikirim ke Telegram (notif bot). Setujui dari sana atau lewat CLI — kode sengaja tidak pernah tampil di web.</p>
          <ul className="space-y-2">
            {(st.gates ?? []).map((g) => (
              <li key={g.id} className="rounded-lg border border-line bg-panel2 p-2">
                <div className="flex items-center gap-2 text-[10px] text-dim">
                  <span className="rounded px-1.5 py-0.5 font-semibold text-alert">#{g.id} {g.kind}</span>
                  <span>{g.age_min} menit</span>
                </div>
                <p className="mt-1 text-[11px] leading-snug">{g.summary ?? "—"}</p>
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {/* ===== AKTIVITAS TERAKHIR (event stream) ===== */}
      <section className="rounded-2xl border border-line bg-panel p-4">
        <h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-dim">🧾 Aktivitas terakhir</h3>
        {st.events.length === 0 ? (
          <p className="py-2 text-xs text-dim">Belum ada aktivitas — mulai jalan pas F5b (cron hat-exec).</p>
        ) : (
          <ul className="space-y-1.5">
            {st.events.slice(0, 10).map((e) => (
              <li key={e.id} className="flex items-start gap-2 text-xs">
                <span className="shrink-0">{KIND_ICON[e.kind] ?? "•"}</span>
                <span className="min-w-0 flex-1">
                  <b className="font-semibold">{e.card ?? e.kind}</b>
                  {e.detail && <span className="text-dim"> — {e.detail}</span>}
                </span>
                <span className="shrink-0 text-[10px] text-dim">{ago(e.at)}</span>
              </li>
            ))}
          </ul>
        )}
      </section>

      {/* ===== HASIL HARI INI ===== */}
      {st.results_today.length > 0 && (
        <section className="rounded-2xl border border-moss/30 bg-moss/5 p-4">
          <h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-moss">✅ Selesai hari ini ({st.results_today.length})</h3>
          <ul className="space-y-1.5">
            {st.results_today.map((d) => (
              <li key={String(d.id)} className={`text-xs ${freshDone.includes(String(d.id)) ? "res-pop" : ""}`}>
                <b>{String(d.name)}</b> — <span className="text-dim">{String(d.outcome ?? "")}</span>
                {d.reward ? <span className="ml-1 text-moss">· {String(d.reward)}</span> : null}
              </li>
            ))}
          </ul>
        </section>
      )}

      {/* ===== SUB-TAB ANALISA (F9b) ===== */}
      <section className="rounded-2xl border border-line bg-panel p-4">
        <div className="mb-3 flex gap-2">
          <button onClick={() => setSub("kerja")}
            className={`flex-1 rounded-lg px-3 py-2 min-h-9 text-[11px] font-semibold ${sub === "kerja" ? "bg-signal/15 text-signal" : "text-dim"}`}>Kerja</button>
          <button onClick={() => { setSub("analisa"); fetch("/api/exec/research").then((r) => r.json()).then((d) => d.ok && setRes(d)).catch(() => {}); }}
            className={`flex-1 rounded-lg px-3 py-1.5 text-[11px] font-semibold ${sub === "analisa" ? "bg-signal/15 text-signal" : "text-dim"}`}>
            🔬 Analisa {res?.items?.length ? `(${res.items.length})` : ""}
          </button>
        </div>
        {sub === "analisa" && (
          <>
            {!res?.items?.length ? (
              <p className="py-2 text-xs text-dim">Belum ada kartu yang dianalisa. Riset otomatis jalan tiap 30m untuk kartu di antrean.</p>
            ) : (
              <ul className="space-y-2">
                {res.items.map((it: Record<string, unknown>, i: number) => (
                  <li key={String(it.id)} className="fade-up rounded-xl bg-panel2 p-3 text-xs" style={{ animationDelay: `${i * 40}ms` }}>
                    <div className="flex items-center gap-2">
                      <b className="min-w-0 flex-1 truncate font-semibold">{String(it.name)}</b>
                      {it.in_queue ? <span className="rounded-full bg-signal/20 px-2 py-0.5 text-[9px] text-signal">⏳ antri riset</span> : null}
                      {it.rusak ? <span className="rounded-full bg-alert/10 px-2 py-0.5 text-[10px] text-alert">🗑 data riset rusak</span> : null}
                      {it.belum ? <span className="rounded-full bg-panel2 px-2 py-0.5 text-[9px] text-dim">belum diriset</span> : null}
                      {it.verdict === "layak" && <span className="rounded-full bg-moss/10 px-2 py-0.5 text-[10px] text-moss">✅ layak</span>}
                      {it.verdict === "ragu" && <span className="rounded-full bg-signal/10 px-2 py-0.5 text-[9px] text-dim">⚠️ ragu</span>}
                      {it.verdict === "hindari" && <span className="rounded-full bg-alert/10 px-2 py-0.5 text-[10px] text-alert">🚨 hindari</span>}
                    </div>
                    <div className="mt-1 text-[10px] text-dim">
                      {it.rusak
                        ? "Data riset korup di DB — tekan 🔄 riset ulang untuk menimpa."
                        : it.belum
                          ? "Belum diriset — antrean diproses tiap 30 menit."
                          : `${String(it.mentions)} pesan · ${String(it.chats)} chat · hype ${String(it.hype)} · usia ${String(it.age_days)}h`}
                      {it.status_kartu === "acc" ? " · di antrean exec" : ""}
                    </div>
                    {it.ringkasan ? <p className="mt-1.5 line-clamp-3 text-[11px]">{String(it.ringkasan)}</p> : null}
                    {it.perubahan ? <p className="mt-1 rounded bg-base px-2 py-1 text-[10px] text-signal">🔄 {String(it.perubahan)}</p> : null}
                    {Array.isArray(it.scam_flags) && it.scam_flags.length > 0 && (
                      <ul className="mt-1 space-y-0.5">
                        {(it.scam_flags as string[]).slice(0, 3).map((f, j) => (
                          <li key={j} className="text-[10px] text-alert/80">⚠️ {f}</li>
                        ))}
                      </ul>
                    )}
                    {Array.isArray(it.quest_terlewat) && it.quest_terlewat.length > 0 && (
                      <details className="mt-1">
                        <summary className="cursor-pointer text-[10px] text-link">💡 {it.quest_terlewat.length} quest terlewat</summary>
                        <ul className="mt-1 space-y-0.5">
                          {(it.quest_terlewat as string[]).slice(0, 6).map((q, j) => (
                            <li key={j} className="text-[10px] text-dim">• {q}</li>
                          ))}
                        </ul>
                      </details>
                    )}
                    <div className="mt-2 flex gap-2">
                      <button onClick={async () => {
                        await fetch("/api/exec/research", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id: it.id, action: "research" }) });
                        const d = await fetch("/api/exec/research").then((x) => x.json());
                        setRes(d);
                      }} className="rounded border border-line bg-base px-2.5 py-1 text-[10px]">🔄 riset ulang</button>
                      {it.status_kartu === "acc" && (
                        <button onClick={async () => {
                          if (!confirm(`Batalkan ${String(it.name)} dari antrean eksekusi?\nKartu balik ke Peluang + analisa ulang.`)) return;
                          await fetch("/api/exec/research", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id: it.id, action: "cancel" }) });
                          const d = await fetch("/api/exec/research").then((x) => x.json());
                          setRes(d);
                        }} className="rounded border border-alert/50 bg-alert/10 px-2.5 py-1 text-[10px] text-alert">✕ batalkan + analisa ulang</button>
                      )}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </>
        )}
      </section>
    </div>
  );
}
