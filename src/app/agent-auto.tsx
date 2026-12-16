"use client";
import { useCallback, useEffect, useRef, useState } from "react";

// Tab AUTO PILOT (F4 7 Des): mode auto nyala via toggle + modal konfirmasi
// setup summary. Two sub-tabs: Setup (Apply → autopilot.yaml) & Status
// (live aa dashboard). Everything goes through /api/aa/* (auth cookie). No secrets on the web.

type Mode = "off" | "standby" | "semi" | "auto";
interface ModeState { ok: boolean; mode: Mode; semi_locked: boolean; auto_locked: boolean; exec_enabled: string }
interface AaStatus {
  aa_mode?: string | null; kill?: boolean; wallet_mode?: string | null; wallet_label?: string | null;
  wallets?: number | null; identity?: string | null; gates_pending?: number; quest_items_count?: number;
  quests?: Record<string, number>; autopilot?: any; ts?: string;
}
interface SetupCfg {
  enabled: boolean; max_quests_per_run: number; active_hours: number[];
  modules: Record<string, boolean>; intervals: Record<string, number>; limit_per_day: Record<string, number>;
}

const MODULES: Array<[string, string]> = [
  ["radar", "Radar scan"], ["follow", "Social follow"], ["warm", "Jaga sesi"],
  ["quests", "Daily quests"], ["daily", "Daily streaks"], ["faucet", "Faucet"],
  ["campaign", "Campaign testnet"], ["chat", "Discord chat"],
];

export default function AgentAuto() {
  const [mode, setMode] = useState<Mode>("standby");
  const [aa, setAa] = useState<AaStatus | null>(null);
  const [setup, setSetup] = useState<SetupCfg | null>(null);
  const [driver, setDriver] = useState("gate_scanner");
  const [autoApprove, setAutoApprove] = useState(true);
  const [tickBusy, setTickBusy] = useState(false);
  const [scanBusy, setScanBusy] = useState(false);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [confirmMode, setConfirmMode] = useState<Mode>("auto");
  const [saving, setSaving] = useState(false);
  const [tab, setTab] = useState<"setup" | "status">("status");
  const [msg, setMsg] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [m, s, a, d, ap] = await Promise.all([
        fetch("/api/aa/mode").then((r) => r.json()),
        fetch("/api/aa/status").then((r) => r.json()),
        fetch("/api/aa/autoapprove").then((r) => r.json()),
        fetch("/api/aa/driver").then((r) => r.json()),
        fetch("/api/aa/autopilot").then((r) => r.json()),
      ]);
      setMode(m.mode ?? "standby");
      setAa(s);
      setAutoApprove(a.auto_autoapprove ?? true);
      setDriver(d.driver ?? "gate_scanner");
      if (ap.parsed) {
        const p = ap.parsed;
        setSetup({
          enabled: !!p.enabled, max_quests_per_run: p.max_quests_per_run ?? 1,
          active_hours: Array.isArray(p.active_hours) ? p.active_hours : [7, 24],
          modules: p.modules ?? {}, intervals: p.intervals ?? {}, limit_per_day: p.limit_per_day ?? {},
        });
      }
    } catch { /* jaringan goyang — poll berikutnya */ }
  }, []);

  useEffect(() => { load(); const t = setInterval(load, 8000); return () => clearInterval(t); }, [load]);

  const flash = (x: string) => { setMsg(x); setTimeout(() => setMsg(null), 3500); };

  const applyMode = async (next: Mode) => {
    // Setup summary confirmation when enabling an active mode (A8)
    if ((next === "auto" || next === "semi") && mode === "standby") {
      setConfirmMode(next); setConfirmOpen(true); return;
    }
    await postMode(next);
  };

  const postMode = async (next: Mode) => {
    const r = await fetch("/api/aa/mode", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ mode: next }) });
    const j = await r.json();
    if (j.ok === false) flash(`⚠️ ${j.error ?? "failed"}`);
    else { setMode(j.mode ?? next); flash(`Mode → ${j.mode}`); }
    load();
  };

  const applySetup = async () => {
    setSaving(true);
    try {
      // save the current setup state to autopilot.yaml (Apply)
      const patch: Record<string, any> = {
        enabled: setup?.enabled ?? false, max_quests_per_run: setup?.max_quests_per_run ?? 1,
        active_hours: setup?.active_hours ?? [7, 24],
      };
      for (const [k] of MODULES) if (setup?.modules && k in setup.modules) patch[`modules.${k}`] = setup.modules[k];
      if (setup?.intervals) for (const [k, v] of Object.entries(setup.intervals)) patch[`intervals.${k}`] = v;
      if (setup?.limit_per_day) for (const [k, v] of Object.entries(setup.limit_per_day)) patch[`limit_per_day.${k}`] = v;
      const r = await fetch("/api/aa/autopilot", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ patch }) });
      const j = await r.json();
      if (j.ok === false) flash(`⚠️ ${j.error ?? "apply failed"}`);
      else flash("💾 Setup saved (autopilot.yaml)");
    } finally { setSaving(false); load(); }
  };

  const tick = async () => {
    setTickBusy(true);
    try {
      const r = await fetch("/api/aa/tick", { method: "POST" });
      const j = await r.json();
      flash(j.ok === false ? `⚠️ ${j.error ?? "failed"}` : "✅ tick done");
    } finally { setTickBusy(false); load(); }
  };

  const scan = async () => {
    setScanBusy(true);
    try {
      const r = await fetch("/api/aa/radar", { method: "POST" });
      const j = await r.json();
      flash(j.ok === false ? `⚠️ ${j.error ?? "failed"}` : `✅ radar scan: +${j.created ?? 0} cards (skipped ${j.skipped ?? 0})`);
    } finally { setScanBusy(false); load(); }
  };

  const banner = mode === "auto" ? { icon: "⚡", txt: "Auto Pilot bekerja — Semi terkunci", cls: "bg-signal/15 text-signal" }
    : mode === "semi" ? { icon: "~", txt: "Semi Auto bekerja — Auto terkunci", cls: "bg-moss/15 text-moss" }
    : { icon: "🌿", txt: "Standby — nothing is running", cls: "bg-panel2 text-dim" };

  const killTxt = aa?.kill ? "🔴 KILL" : "🟢 normal";

  return (
    <section className="space-y-4">
      {/* Banner status (ModeBanner) */}
      <div className={`flex items-center justify-between rounded-xl border border-line px-4 py-2.5 text-sm font-semibold ${banner.cls}`}>
        <span>{banner.icon} {banner.txt}</span>
        <button onClick={() => applyMode(mode === "auto" ? "standby" : "auto")}
          className="rounded-lg border border-line bg-panel px-3 py-1 text-xs active:scale-95">
          {mode === "auto" ? "⏹ Turn off" : mode === "semi" ? "🔒 (semi)" : "▶ Turn on Auto"}
        </button>
      </div>
      {msg && <div className="rounded-lg border border-line bg-panel px-3 py-2 text-xs">{msg}</div>}

      {/* Toggle sub-tab */}
      <div className="flex gap-2">
        {(["status", "setup"] as const).map((t) => (
          <button key={t} onClick={() => setTab(t)}
            className={`rounded-lg px-4 py-1.5 text-sm ${tab === t ? "bg-moss/20 text-moss font-semibold" : "bg-panel2 text-dim"}`}>
            {t === "status" ? "📋 Status" : "⚙️ Setup"}
          </button>
        ))}
      </div>

      {tab === "status" ? (
        <>
          {/* AA summary */}
          <div className="grid grid-cols-2 gap-2">
            <Stat label="Mode aa" v={aa?.aa_mode ?? "…"} />
            <Stat label="Identity" v={aa?.identity ?? "…"} />
            <Stat label="Wallet" v={`${aa?.wallet_label ?? "…"} (${aa?.wallets ?? "?"})`} />
            <Stat label="Status" v={killTxt} />
          </div>
          <div className="rounded-xl border border-line bg-panel p-4">
            <h3 className="mb-2 text-sm font-semibold">🤖 Autopilot</h3>
            <div className="grid grid-cols-2 gap-x-4 gap-y-1 text-xs">
              <Row k="enabled" v={setup?.enabled ? "ON" : "OFF"} />
              <Row k="quests today" v={`${aa?.autopilot?.budgets?.quests_today ?? 0} / ${aa?.autopilot?.budgets?.quest_limit ?? 25}`} />
              <Row k="max_quests_per_run" v={String(setup?.max_quests_per_run ?? 1)} />
              <Row k="quest pool" v={poolTxt(aa?.quests)} />
              <Row k="gates pending" v={String(aa?.gates_pending ?? 0)} />
              <Row k="active_hours" v={setup?.active_hours?.join("–") ?? "7–24"} />
            </div>
            <div className="mt-3 flex flex-wrap gap-2">
              <button onClick={tick} disabled={tickBusy} className="rounded-lg border border-line bg-panel2 px-3 py-1.5 text-xs active:scale-95 disabled:opacity-40">
                {tickBusy ? "⏳ ticking…" : "▶ tick now"}
              </button>
              <button onClick={scan} disabled={scanBusy} className="rounded-lg border border-line bg-panel2 px-3 py-1.5 text-xs active:scale-95 disabled:opacity-40">
                {scanBusy ? "⏳ scan…" : "📡 Scan radar"}
              </button>
            </div>
          </div>

          {/* Driver sumber */}
          <div className="rounded-xl border border-line bg-panel p-4">
            <h3 className="mb-2 text-sm font-semibold">🎯 Card source driver</h3>
            <div className="flex gap-2">
              {(["gate_scanner", "radar"] as const).map((d) => (
                <button key={d} onClick={async () => {
                  const r = await fetch("/api/aa/driver", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ driver: d }) });
                  const j = await r.json(); if (j.ok) setDriver(d); load();
                }}
                  className={`rounded-lg px-3 py-1.5 text-xs ${driver === d ? "bg-moss/20 text-moss font-semibold" : "bg-panel2 text-dim"}`}>
                  {d === "gate_scanner" ? "📥 Gate scanner" : "📡 Radar scan"}
                </button>
              ))}
            </div>
            <p className="mt-2 text-[11px] text-dim">Pilih SATU driver — anti double-scan. Gate scanner = poll+screen chat existing; Radar = aa radar scan.</p>
          </div>

          {/* Parkir ACC toggle */}
          <div className="flex items-center justify-between rounded-xl border border-line bg-panel p-4">
            <div>
              <div className="text-sm font-semibold">🤖 Parkir-ACC</div>
              <div className="text-[11px] text-dim">{autoApprove ? "ON — projects park first, waiting for ACC per card" : "OFF — auto langsung kerjakan"}</div>
            </div>
            <button onClick={async () => {
              const r = await fetch("/api/aa/autoapprove", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ value: !autoApprove }) });
              const j = await r.json(); if (j.ok) { setAutoApprove(j.auto_autoapprove); flash(j.auto_autoapprove ? "🅿️ parkir-ACC ON" : "⚡ auto langsung ON"); }
            }}
              className={`relative h-6 w-11 rounded-full transition ${autoApprove ? "bg-moss" : "bg-panel2"}`}>
              <span className={`absolute top-0.5 h-5 w-5 rounded-full bg-white transition-all ${autoApprove ? "left-[22px]" : "left-0.5"}`} />
            </button>
          </div>
        </>
      ) : (
        <>
          {/* Setup */}
          <div className="rounded-xl border border-line bg-panel p-4">
            <h3 className="mb-2 text-sm font-semibold">⚙️ Setup Auto Pilot</h3>
            <label className="flex cursor-pointer items-center justify-between rounded-lg px-1 py-1.5 text-sm hover:bg-panel2">
              Autopilot active (aa)
              <input type="checkbox" checked={!!setup?.enabled} onChange={(e) => setSetup((s) => s ? { ...s, enabled: e.target.checked } : s)}
                className="h-4 w-4 accent-[#00c805]" />
            </label>
            <div className="mt-2 grid grid-cols-2 gap-1">
              {MODULES.map(([k, label]) => (
                <label key={k} className="flex cursor-pointer items-center justify-between rounded-lg px-1 py-1 text-sm hover:bg-panel2">
                  {label}
                  <input type="checkbox" checked={!!setup?.modules?.[k]}
                    onChange={(e) => setSetup((s) => s ? { ...s, modules: { ...s.modules, [k]: e.target.checked } } : s)}
                    className="h-4 w-4 accent-[#00c805]" />
                </label>
              ))}
            </div>
            <div className="mt-3 grid grid-cols-2 gap-3">
              <label className="block">
                <span className="text-xs text-dim">max_quests_per_run</span>
                <input type="number" min={1} value={setup?.max_quests_per_run ?? 1}
                  onChange={(e) => setSetup((s) => s ? { ...s, max_quests_per_run: Number(e.target.value) || 1 } : s)}
                  className="w-full rounded-lg bg-panel2 px-2 py-1.5 text-sm" />
              </label>
              <label className="block">
                <span className="text-xs text-dim">Quest quota/day</span>
                <input type="number" min={1} value={setup?.limit_per_day?.quests ?? 25}
                  onChange={(e) => setSetup((s) => s ? { ...s, limit_per_day: { ...s.limit_per_day, quests: Number(e.target.value) || 25 } } : s)}
                  className="w-full rounded-lg bg-panel2 px-2 py-1.5 text-sm" />
              </label>
              <label className="block">
                <span className="text-xs text-dim">Interval quests (mnt)</span>
                <input type="number" min={1} value={setup?.intervals?.quests_min ?? 8}
                  onChange={(e) => setSetup((s) => s ? { ...s, intervals: { ...s.intervals, quests_min: Number(e.target.value) || 8 } } : s)}
                  className="w-full rounded-lg bg-panel2 px-2 py-1.5 text-sm" />
              </label>
              <label className="block">
                <span className="text-xs text-dim">Start hour (WIB)</span>
                <input type="number" min={0} max={23} value={setup?.active_hours?.[0] ?? 7}
                  onChange={(e) => setSetup((s) => s ? { ...s, active_hours: [Number(e.target.value) || 7, s.active_hours?.[1] ?? 24] } : s)}
                  className="w-full rounded-lg bg-panel2 px-2 py-1.5 text-sm" />
              </label>
            </div>
            <button onClick={applySetup} disabled={saving}
              className="mt-3 w-full rounded-lg bg-moss/20 px-4 py-2 text-sm font-semibold text-moss active:scale-95 disabled:opacity-40">
              {saving ? "⏳ Menyimpan…" : "💾 Terapkan"}
            </button>
          </div>
        </>
      )}

      {/* Setup summary confirmation modal (A8) */}
      {confirmOpen && (
        <div className="fixed inset-0 z-50 flex items-end justify-center bg-black/60 p-4">
          <div className="w-full max-w-sm rounded-2xl border border-line bg-panel p-4">
            <h3 className="mb-1 text-base font-semibold">Konfirmasi {confirmMode === "auto" ? "Auto Pilot" : "Semi Auto"}</h3>
            <p className="mb-3 text-xs text-dim">Setup summary that will be used:</p>
            <div className="mb-3 space-y-1 rounded-lg bg-panel2 p-3 text-xs">
              <Row k="Driver sumber" v={driver === "gate_scanner" ? "Gate scanner" : "Radar scan"} />
              <Row k="Autopilot active" v={setup?.enabled ? "ON" : "OFF"} />
              <Row k="max_quests_per_run" v={String(setup?.max_quests_per_run ?? 1)} />
              <Row k="Quest quota/day" v={String(setup?.limit_per_day?.quests ?? 25)} />
              <Row k="Interval quests" v={`${setup?.intervals?.quests_min ?? 8} mnt`} />
              <Row k="Parkir-ACC" v={autoApprove ? "ON (aman)" : "OFF"} />
              <Row k="Identity" v={aa?.identity ?? "executor1"} />
              <Row k="Mode aa" v={aa?.aa_mode ?? "balanced"} />
              <Row k="Active hours" v={setup?.active_hours?.join("–") ?? "7–24"} />
            </div>
            <div className="flex gap-2">
              <button onClick={() => setConfirmOpen(false)} className="flex-1 rounded-lg bg-panel2 px-3 py-2 text-sm active:scale-95">Cancel</button>
              <button onClick={async () => { setConfirmOpen(false); await postMode(confirmMode); }}
                className="flex-1 rounded-lg bg-moss/20 px-3 py-2 text-sm font-semibold text-moss active:scale-95">
                ✔ Terapkan & aktifkan
              </button>
            </div>
          </div>
        </div>
      )}
    </section>
  );
}

function Stat({ label, v }: { label: string; v: string }) {
  return (
    <div className="rounded-xl border border-line bg-panel p-3">
      <div className="text-[11px] text-dim">{label}</div>
      <div className="text-sm font-semibold">{v}</div>
    </div>
  );
}
function Row({ k, v }: { k: string; v: string }) {
  return (
    <div className="flex items-center justify-between">
      <span className="text-dim">{k}</span>
      <span className="font-medium">{v}</span>
    </div>
  );
}
function poolTxt(q?: Record<string, number>): string {
  if (!q) return "…";
  const parts = Object.entries(q).map(([k, n]) => `${k}:${n}`);
  return parts.join(" · ") || "empty";
}
