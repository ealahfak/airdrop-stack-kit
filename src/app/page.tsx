"use client";
import { todayWIB, taskDone } from "@/lib/day";
import { useEffect, useRef, useState } from "react";

import AgentTab from "./agent-tab";
import AaDailyTab from "./aa-daily-tab";
import QueueLane from "./queue-lane";
import AgentAuto from "./agent-auto";
import Heatmap from "@/components/ui/Heatmap";
import ActivityChart from "@/components/ui/ActivityChart";
import DonutChart, { type Segment } from "@/components/ui/DonutChart";
import { timeAgo, safeHref } from "@/lib/format";

interface Opp {
  id: number; name: string; tier: string; quest_type: string; chat: string;
  links_json: string; body: string; outcome: string | null; reward: string | null;
  created_at: string; status: string; enrichment: string | null;
  // hasil hat-probe (F7a) — dulu cuma ditulis ke settings, tak pernah tampil
  probe_verdict?: string | null; probed_at?: string | null;
  probe_fields?: number | null; probe_elements?: number | null;
  probe_title?: string | null; probe_url?: string | null;
  probe_shot?: string | null; probe_n?: number | null;
  probe_escalated?: number | null;
}
type UpdateRec = { at: string; ringkasan: string; hint?: string; n_pesan: number; sample?: Array<{ chat: string; date: string; text: string }> };
type UpdGroup = { project_id: number; name: string; tier?: string; opp_id?: number | null; updates: UpdateRec[]; watermark?: string };
interface Task {
  id: number; title: string; freq: string; link: string | null; chain: string | null;
  last_done_date: string | null;
}
interface Project {
  id: number; opp_id: number | null; name: string; url: string | null; category: string;
  status: string; reff: string | null; notes: string | null;
  mode?: string | null; phase?: string | null; bucket?: string;
  tasks: Task[]; done_ratio: string; done_pct: number; all_done: boolean;
  active_days?: string[]; streak?: number; cron_error?: string | null; cron_count?: number;
}
interface Chat { key: string; title: string }
interface Enrichment { funding?: string; tokenomics?: string; x_followers?: string }
interface DialogItem {
  id: string | null; username: string | null; title: string;
  kind: "channel" | "supergroup" | "group" | "dm"; forum: boolean;
  participants: number | null; monitored: boolean;
}

const TIER_STYLE: Record<string, { spine: string; label: string }> = {
  S: { spine: "border-tier-s", label: "text-tier-s" },
  A: { spine: "border-tier-a/70", label: "text-tier-a" },
  B: { spine: "border-tier-b/60", label: "text-tier-b" },
  C: { spine: "border-line", label: "text-dim" },
};
const CATS = ["airdrop", "testnet", "mainnet", "quest", "node", "nft", "waitlist", "bounty", "social", "other"];
// Label jenis untuk chip filter Garapan — nilai data `waitlist`, teks "whitelist"
// (istilah yang dipakai operator; nilainya TIDAK diganti supaya screener & template
// aa yang sudah hidup tidak pecah).
const GJENIS: Array<{ v: string; l: string }> = [
  { v: "airdrop", l: "🪂 airdrop" },
  { v: "testnet", l: "🌐 testnet" },
  { v: "waitlist", l: "📝 whitelist" },
  { v: "quest", l: "❓ quest" },
  { v: "nft", l: "🖼️ nft" },
  { v: "bounty", l: "🐞 bounty" },
  { v: "node", l: "⛓️ node" },
  { v: "mainnet", l: "🏦 mainnet" },
  { v: "bot", l: "🤖 bot" },
  { v: "social", l: "📢 social" },
  { v: "other", l: "📦 other" },
];
const BUCKET_LABEL: Record<string, string> = { harian: "⏱ daily", sekali: "1× sekali", fase: "🧭 fase", selesai: "✓ selesai", arsip: "📦 arsip" };
const TABS = ["peluang", "garapan", "agent", "setelan"] as const;
type Tab = (typeof TABS)[number];

/* ── ikon nav — port dari v1 Header.tsx (stroke 1.75) ── */
function Icon({ children, size = 20 }: { children: React.ReactNode; size?: number }) {
  return (
    <svg xmlns="http://www.w3.org/2000/svg" width={size} height={size} viewBox="0 0 24 24" fill="none"
      stroke="currentColor" strokeWidth={1.75} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" className="shrink-0">
      {children}
    </svg>
  );
}
const ICONS: Record<Tab, () => React.JSX.Element> = {
  peluang: () => (
    <Icon>
      <path d="M3 17l6-6 4 4 8-8" />
      <path d="M15 7h6v6" />
    </Icon>
  ),
  garapan: () => (
    <Icon>
      <path d="M20 12V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h6" />
      <path d="M12 11v3l2 1" />
    </Icon>
  ),
  agent: () => (
    <Icon>
      <rect x="5" y="7" width="14" height="11" rx="3" />
      <path d="M12 3v4M9 13h.01M15 13h.01M9.5 16h5" />
    </Icon>
  ),
  setelan: () => (
    <Icon>
      <path d="M4 6h9M17 6h3M4 12h3M11 12h9M4 18h9M17 18h3" />
      <circle cx="15" cy="6" r="2" />
      <circle cx="9" cy="12" r="2" />
      <circle cx="15" cy="18" r="2" />
    </Icon>
  ),
};
const TAB_LABEL: Record<Tab, string> = { peluang: "Peluang", garapan: "Garapan", agent: "Agent", setelan: "Setelan" };

/* ── filter jenis (12 Des): grup + label, dipakai dropdown custom (bukan native
   select — native iOS/Android render picker sendiri, pecah di HP). ── */
type TypeFilter = "semua" | "quest" | "testnet" | "mainnet" | "node" | "bot" | "waitlist" | "nft" | "bounty" | "social" | "other";
const TYPE_LABEL: Record<TypeFilter, string> = {
  semua: "Semua jenis", quest: "Quest", testnet: "Testnet", mainnet: "Mainnet",
  node: "Node", bot: "Bot", waitlist: "Waitlist", nft: "NFT / Mint",
  bounty: "Bug Bounty", social: "Social", other: "Other",
};
const TYPE_GROUPS: Array<{ label: string; items: Array<{ v: TypeFilter; l: string }> }> = [
  { label: "🎁 Airdrop", items: [ { v: "quest", l: "Quest" }, { v: "testnet", l: "Testnet" }, { v: "mainnet", l: "Mainnet" }, { v: "node", l: "Node" }, { v: "bot", l: "Bot" } ] },
  { label: "✍️ Akses", items: [ { v: "waitlist", l: "Waitlist" } ] },
  { label: "🖼️ Aset", items: [ { v: "nft", l: "NFT / Mint" } ] },
  { label: "🐞 Bounty", items: [ { v: "bounty", l: "Bug Bounty" } ] },
  { label: "📢 Lain", items: [ { v: "social", l: "Social" }, { v: "other", l: "Other" } ] },
];

/** URL di teks instruksi → link pendek bisa diklik ("buka link ↗"), bukan teks panjang. */
function renderBodyWithLinks(body: string) {
  const parts = body.trim().slice(0, 3000).split(/(https?:\/\/\S+)/g);
  return parts.map((part, i) =>
    /^https?:\/\//.test(part) ? (
      <a key={i} href={part} target="_blank" rel="noreferrer"
        className="mx-0.5 inline-flex max-w-full items-center gap-0.5 rounded bg-link/10 px-1.5 align-baseline text-[12px] text-link underline decoration-link/40 underline-offset-2">
        🔗 link {Math.floor(i / 2) + 1} ↗
      </a>
    ) : (
      part
    ),
  );
}

export default function Home() {
  const [tab, setTab] = useState<Tab>("peluang");
  const [agentMode, setAgentMode] = useState<"semi" | "daily" | "auto">("semi");
  const [revokeArm, setRevokeArm] = useState(false);
  const [opps, setOpps] = useState<Opp[]>([]);
  // F2-A: kartu yang sudah masuk garapan. Dulu tak pernah di-fetch → kartu
  // in-progress invisible (Peluang cuma status=new, Garapan list project).
  const [garapCards, setGarapCards] = useState<Opp[]>([]);
  // F5a: kartu yang sudah di-ACC. Dulu tak punya permukaan UI -> operator klik
  // "Auto" lalu kartu HILANG tanpa jejak (queue cuma kelihatan di tab Agent).
  const [accCards, setAccCards] = useState<Opp[]>([]);
  const [oppView, setOppView] = useState<"new" | "garap" | "acc">("new");
  const [projects, setProjects] = useState<Project[]>([]);
  // Garapan v1.1: satu halaman, bucket di server (harian/sekali/fase/selesai/arsip).
  const [gBucket, setGBucket] = useState<"harian" | "sekali" | "fase" | "selesai" | "arsip">("harian");
  const [gCounts, setGCounts] = useState<Record<string, number>>({});
  // Filter jenis di Garapan — multi-pilih, di-AND dengan baris bucket
  // ("Harian" + "testnet" = daily testnet). Kosong = semua jenis.
  const [gJenis, setGJenis] = useState<Set<string>>(new Set());
  const [chats, setChats] = useState<Chat[]>([]);
  const [live, setLive] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [dialog, setDialog] = useState<{ opp: Opp; mode: "garap" | "done" | "skip" } | null>(null);
  const [text, setText] = useState("");
  const [reward, setReward] = useState("");
  const [newKey, setNewKey] = useState("");
  const [projUrl, setProjUrl] = useState("");
  const [projCat, setProjCat] = useState("testnet");
  const [taskDraft, setTaskDraft] = useState<{ pid: number; title: string; freq: string } | null>(null);
  const [toast, setToast] = useState("");
  // animasi centang: hanya baris yang BARU di-toggle yang beranimasi (bukan semua task
  // selesai saat mount — 80 kartu x pop = riuh).
  const [justToggled, setJustToggled] = useState<number | null>(null);
  // C: toast keluar dengan animasi (dulu hilang mendadak saat timer 2,6 detik habis)
  const [toastOut, setToastOut] = useState(false);
  const toastOutTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  // E: kartu yang sedang keluar — animasi 170ms dulu, baru daftar di-refresh
  const [leaving, setLeaving] = useState<number[]>([]);
  const [leavingTask, setLeavingTask] = useState<number[]>([]);
  const [confirmDel, setConfirmDel] = useState<Project | null>(null);
  const [dialogs, setDialogs] = useState<Array<DialogItem> | null>(null);
  const [dlgQuery, setDlgQuery] = useState("");
  const [dlgBusy, setDlgBusy] = useState(false);
  const [tgState, setTgState] = useState<{ configured: boolean; loggedIn: boolean } | null>(null);
  const [loginForm, setLoginForm] = useState({ phone: "", code: "", password: "", step: 1 });
  const [scanning, setScanning] = useState(false);
  const [reffEdit, setReffEdit] = useState<number | null>(null);
  const [llm, setLlm] = useState<Record<string, string>>({});
  const llmPoll = useRef<ReturnType<typeof setInterval> | null>(null);
  useEffect(() => () => { if (llmPoll.current) clearInterval(llmPoll.current); }, []); // tab pindah/komponen lepas: hentikan poll
  // Esc menutup dialog konfirmasi mana pun — dialog ini <div> biasa, bukan <dialog>,
  // jadi tanpa listener ini tombol Esc tidak melakukan apa-apa (uji 2 Des: modal nempel).
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      setConfirmDel(null); setConfirmDelCard(null); setConfirmUnGarap(null); setConfirmChat(null);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  // Gate AA (10 Des): scope gate + checkbox fungsi LLM. Nilai LIVE dibaca dari
  // ~/.airdrop-agent/.env lewat /api/settings/gate — UI tidak menyimpan salinan.
  const [stTab, setStTab] = useState<"umum" | "gate">("umum");
  const [gateLive, setGateLive] = useState<{ scope?: string; switches?: Record<string, string>; settings?: Record<string, string> } | null>(null);
  const [gatePick, setGatePick] = useState<string>("");
  const [gateBusy, setGateBusy] = useState(false);
  const [aaAll, setAaAll] = useState<{ busy?: boolean; done?: Record<string, unknown> } | null>(null);
  const [llmTest, setLlmTest] = useState<{ busy?: boolean; run?: string; elapsed?: number; done?: Record<string, unknown> & { verdict?: string; provider?: string; model?: string; latency_s?: number; fallback_dipakai?: boolean; run?: string; ok?: boolean; output?: string } } | null>(null);
  const [tierFilter, setTierFilter] = useState<"semua" | "S" | "A" | "B" | "C" | "update">("semua");
  const [typeFilter, setTypeFilter] = useState<TypeFilter>("semua");
  const [typeOpen, setTypeOpen] = useState(false);
  const [updates, setUpdates] = useState<UpdGroup[] | null>(null);
  const [qOpp, setQOpp] = useState("");
  const [qGar, setQGar] = useState("");
  const [garFilter, setGarFilter] = useState<"semua" | "nunggu" | "beres">("semua");
  const [taskEdit, setTaskEdit] = useState<{ task: Task; title: string; link: string } | null>(null);
  const [phaseEdit, setPhaseEdit] = useState<{ id: number; text: string } | null>(null);
  const [confirmDelCard, setConfirmDelCard] = useState<Opp | null>(null);
  const [confirmChat, setConfirmChat] = useState<string | null>(null);
  const [confirmUnGarap, setConfirmUnGarap] = useState<Project | null>(null);
  const [expanded, setExpanded] = useState<number | null>(null);
  const toastTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  // helpers v1-port: enrichment parse + rarity
  const tryEnr = (s: string | null): Enrichment | null => {
    try { return JSON.parse(s ?? "null") as Enrichment; } catch { return null; }
  };
  const fundOf = (o: Opp): string => {
    const f = (tryEnr(o.enrichment)?.funding ?? "").trim();
    return f && !/^(unknown|n\/a|-|—)$/i.test(f) ? f : "";
  };
  // Verdict probe -> label pendek + warna. `dead` = kartu mati, jangan digarap.
  const PROBE_STYLE: Record<string, { icon: string; label: string; cls: string }> = {
    "dead":       { icon: "💀", label: "mati",       cls: "border-alert/50 bg-alert/10 text-alert" },
    "cf-blocked": { icon: "🛡️", label: "CF",         cls: "border-signal/50 bg-signal/10 text-signal" },
    "wallet-page":{ icon: "👛", label: "wallet",     cls: "border-tier-a/60 bg-tier-a/10 text-tier-a" },
    "form-only":  { icon: "📝", label: "form",       cls: "border-moss/50 bg-moss/10 text-moss" },
    "newsletter-only": { icon: "📧", label: "newsletter", cls: "border-line bg-panel2 text-dim" },
    "ambiguous":  { icon: "❓", label: "ambigu",     cls: "border-line bg-panel2 text-dim" },
    // Dua verdict ini lahir dari kartu yang link-nya cuma x.com/t.me: tujuan
    // programnya ada, tapi bukan halaman web yang bisa diprobe headless.
    "mini-app":   { icon: "📱", label: "mini-app",   cls: "border-tier-b/60 bg-tier-b/10 text-tier-b" },
    "no-target":  { icon: "🔗", label: "tanpa URL",  cls: "border-line bg-panel2 text-dim" },
  };
  // Eskalasi didahulukan: kartu yang sudah 2x ambigu dan dilempar ke agen
  // bukan lagi "ambigu biasa" — badge-nya harus beda supaya kelihatan mana
  // yang menunggu tangan agen.
  const probeOf = (o: Opp) =>
    o.probe_escalated
      ? { icon: "🧩", label: "eskalasi", cls: "border-signal/60 bg-signal/10 text-signal" }
      : o.probe_verdict
        ? PROBE_STYLE[o.probe_verdict] ?? null
        : null;

  const rarity = (o: Opp): { sym: string; label: string; color: string } => {
    if (o.quest_type === "testnet" || o.quest_type === "mainnet") return { sym: "★", label: "Rare — quest testnet/mainnet", color: "var(--color-tier-b)" };
    if (fundOf(o)) return { sym: "◆", label: "Uncommon — udah ada funding", color: "var(--color-tier-a)" };
    return { sym: "●", label: "Common — belum ada funding", color: "var(--color-dim)" };
  };

  const say = (msg: string) => {
    setToast(msg);
    setToastOut(false);
    if (toastTimer.current) clearTimeout(toastTimer.current);
    if (toastOutTimer.current) clearTimeout(toastOutTimer.current);
    // 2,45s → mulai animasi keluar; 2,6s → lepas dari DOM (total sama seperti dulu)
    toastOutTimer.current = setTimeout(() => setToastOut(true), 2450);
    toastTimer.current = setTimeout(() => { setToast(""); setToastOut(false); }, 2600);
  };

  /** E: mainkan animasi keluar dulu, baru refresh daftar. Tanpa jeda ini kartu
   *  lenyap seketika dan daftar "melompat" — yang paling kelihatan saat hapus. */
  const leaveThen = (id: number, fn: () => void) => {
    setLeaving((l) => (l.includes(id) ? l : [...l, id]));
    setTimeout(() => { fn(); setLeaving((l) => l.filter((x) => x !== id)); }, 170);
  };

  const load = () => {
    if (tab === "garapan") {
      fetch(`/api/projects?bucket=${gBucket}`).then((r) => r.json()).then((d) => {
        setProjects(d.projects ?? []); setGCounts(d.counts ?? {}); setLoaded(true);
      }).catch(() => setLoaded(true));
    } else if (tab === "peluang") {
      // F2-A: dua view — kartu baru + kartu garap (yang dulu invisible).
      Promise.all([
        fetch("/api/opportunities?status=new").then((r) => r.json()).catch(() => ({})),
        fetch("/api/opportunities?status=garap").then((r) => r.json()).catch(() => ({})),
        fetch("/api/opportunities?status=acc").then((r) => r.json()).catch(() => ({})),
      ]).then(([a, b, c]: [{ opportunities?: Opp[] }, { opportunities?: Opp[] }, { opportunities?: Opp[] }]) => {
        setOpps(a.opportunities ?? []);
        setGarapCards(b.opportunities ?? []);
        setAccCards(c.opportunities ?? []);
        setLoaded(true);
      }).catch(() => setLoaded(true));
    } else {
      fetch("/api/monitored-chats").then((r) => r.json()).then((d) => setChats(d.chats ?? [])).catch(() => {});
      fetch("/api/tg-user/login").then((r) => r.json()).then((d) => setTgState(d)).catch(() => {});
      fetch("/api/settings/llm").then((r) => r.json()).then((d) => setLlm(d.llm ?? {})).catch(() => {});
      fetch("/api/settings/gate").then((r) => r.json()).then((d) => { setGateLive({ scope: d.scope, switches: d.switches }); setGatePick((g) => g || d.scope || "mainnet"); }).catch(() => {});
      setLoaded(true);
    }
  };
  useEffect(load, [tab, gBucket]);
  useEffect(() => {
    fetch("/api/health").then(() => setLive(true)).catch(() => setLive(false));
    const t = setInterval(() => fetch("/api/health").then(() => setLive(true)).catch(() => setLive(false)), 60000);
    return () => clearInterval(t);
  }, []);

  const post = async (url: string, body: unknown, method = "POST") => {
    const r = await fetch(url, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (!r.ok) { const e = await r.json().catch(() => ({ error: "gagal" })); say(`⚠️ ${e.error ?? "gagal"}`); return false; }
    return true;
  };

  const submitDialog = async () => {
    if (!dialog) return;
    const { opp, mode } = dialog;
    if (mode === "garap") {
      const link = (() => { try { return JSON.parse(opp.links_json ?? "[]")[0] ?? null; } catch { return null; } })();
      if (await post("/api/projects", { url: link ?? `https://t.me/${opp.chat}`, category: opp.quest_type, name: opp.name, opp_id: opp.id })) {
        await post("/api/opportunities", { id: opp.id, action: "garap" });
        say(`🎯 ${opp.name} masuk garapan`);
        setDialog(null); leaveThen(opp.id, load);
      }
      return;
    }
    if (!text.trim()) return;
    if (await post("/api/opportunities", { id: opp.id, action: mode, outcome: text.trim(), reward: mode === "done" ? reward.trim() : undefined })) {
      say(mode === "done" ? "✅ outcome tercatat" : "⏭️ skip tercatat");
      setDialog(null); setText(""); setReward(""); leaveThen(opp.id, load);
    }
  };

  // Kartu yang lolos filter aktif — dipakai daftar DAN empty-state (dulu empty-state
  // memakai opps tak terfilter, jadi filter kosong = layar kosong tanpa pesan).
  const visibleOpps = (oppView === "garap" ? garapCards : oppView === "acc" ? accCards : opps).filter((o) => {
    if (tierFilter !== "semua" && tierFilter !== "update" && o.tier !== tierFilter) return false;
    if (typeFilter !== "semua" && o.quest_type !== typeFilter) return false;
    if (qOpp) {
      const q = qOpp.toLowerCase();
      if (!(o.name.toLowerCase().includes(q) || (o.body ?? "").toLowerCase().includes(q) || o.tier.toLowerCase() === q)) return false;
    }
    return true;
  });

  // Kartu Garapan yang lolos filter aktif — dipakai daftar DAN empty-state.
  const gVisible = projects.filter((p) => {
    if (gJenis.size && !gJenis.has(String(p.category || "other"))) return false;
    if (garFilter !== "semua" && (garFilter === "beres" ? p.all_done : !p.all_done)) return false;
    if (qGar) {
      const q = qGar.toLowerCase();
      const inTasks = (p.tasks as Task[]).some((t) => t.title.toLowerCase().includes(q));
      if (!(p.name.toLowerCase().includes(q) || String(p.reff ?? "").toLowerCase().includes(q) || inTasks)) return false;
    }
    return true;
  });

  return (
    <div className="min-h-dvh bg-base text-ink md:pl-56">
      {/* rail kiri — desktop (pola v1 Header.tsx). Mobile tetap top bar + bottom nav. */}
      <aside className="fixed inset-y-0 left-0 z-40 hidden w-56 flex-col border-r border-line bg-base px-3 py-4 md:flex" aria-label="Navigasi utama">
        <div className="flex items-center gap-2.5 px-2">
          <span className={`h-2 w-2 shrink-0 rounded-full ${live ? "live-dot bg-moss" : "bg-alert"}`} />
          <div className="min-w-0 leading-tight">
            <p className="truncate text-sm font-extrabold tracking-tight">Airdrop Tracker</p>
            <p className="truncate text-[11px] text-dim">
              {live ? "poll aktif" : "cek koneksi"} · {tab === "garapan" ? projects.length : opps.length} kartu
            </p>
          </div>
        </div>
        <nav className="mt-6 flex flex-col gap-1">
          {TABS.map((t) => (
            <button key={t} onClick={() => setTab(t)} aria-current={tab === t ? "page" : undefined}
              className={`flex min-h-11 items-center gap-3 rounded-lg px-3 text-sm transition-colors ${
                tab === t ? "bg-panel2 font-semibold text-ink" : "text-dim hover:bg-panel hover:text-ink"
              }`}>
              <span className={tab === t ? "text-signal" : ""}>{ICONS[t]()}</span>
              <span className="flex-1 text-left">{TAB_LABEL[t]}</span>
            </button>
          ))}
        </nav>
      </aside>

      <header className="sticky top-0 z-20 border-b border-line bg-base/90 backdrop-blur md:hidden">
        <div className="mx-auto flex max-w-xl items-center gap-2.5 px-4 py-3">
          <span className={`h-2 w-2 rounded-full ${live ? "live-dot bg-moss" : "bg-alert"}`} />
          <div className="flex-1 leading-tight">
            <h1 className="text-sm font-extrabold tracking-tight">Airdrop Tracker</h1>
            <p className="truncate text-[11px] leading-tight text-dim">
              {live ? "poll aktif" : "cek koneksi"} · {tab === "garapan" ? projects.length : opps.length} kartu
            </p>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-xl px-4 py-4 pb-36 md:max-w-6xl md:px-8 md:py-6 md:pb-12">
        {/* strip statistik (paritas v1) + charts (port v1 B4/B5) — angka sebelum scroll */}
        {(tab === "peluang" || tab === "garapan") && loaded && (
          <>
          <div className="enter mb-4 grid grid-cols-4 gap-2">
            {tab === "garapan" ? (() => {
              const pending = projects.reduce((n, p) => {
                const today = todayWIB();
                // pakai taskDone() + auto_today — sama dengan baris task & API projects;
                // rumus sendiri di sini dulu bikin "task nunggu" beda 10 dari yang tampil.
                return n + p.tasks.filter((t) => {
                  const auto = Boolean((t as unknown as { auto_today?: number | null }).auto_today);
                  return !(taskDone(t.freq, t.last_done_date, today) || auto);
                }).length;
              }, 0);
              const allDone = projects.filter((p) => p.all_done).length;
              return [
                { l: "garapan aktif", v: projects.length },
                { l: "task nunggu", v: pending },
                { l: "beres semua", v: allDone },
              ].map((s) => (
                <div key={s.l} className="rounded-lg border border-line bg-panel px-3 py-2 text-center">
                  <p className={`text-lg font-bold ${s.l === "task nunggu" && s.v > 0 ? "text-signal" : s.l === "beres semua" && s.v > 0 ? "text-moss" : ""}`}>{s.v}</p>
                  <p className="font-mono text-[9px] uppercase tracking-wider text-dim">{s.l}</p>
                </div>
              ));
            })() : [
              { l: "kartu baru", v: opps.length },
              { l: "tier S/A", v: opps.filter((o) => o.tier === "S" || o.tier === "A").length },
              { l: "garap", v: garapCards.length },
              { l: "chat dipantau", v: chats.length || 1 },
            ].map((s) => (
              <div key={s.l} className="rounded-lg border border-line bg-panel px-3 py-2 text-center">
                <p className={`text-lg font-bold ${s.l === "tier S/A" && s.v > 0 ? "text-signal" : ""}`}>{s.v}</p>
                <p className="font-mono text-[9px] uppercase tracking-wider text-dim">{s.l}</p>
              </div>
            ))}
          </div>
          {/* charts port v1 B4/B5 — activity 7 hari + donut jenis garapan */}
          {tab === "garapan" && (() => {
            const perDay = new Map<string, number>();
            for (const p of projects) for (const d of p.active_days ?? []) perDay.set(d, (perDay.get(d) ?? 0) + 1);
            const byCat = new Map<string, number>();
            for (const p of projects) byCat.set(p.category, (byCat.get(p.category) ?? 0) + 1);
            const colors = ["#00c805", "#fc7aef", "#8c78e7", "#81abe8", "#fbbf24", "#e0654f", "#6db3d9", "#97a6b8"];
            const segs: Segment[] = [...byCat.entries()].map(([label, value], i) => ({ label, value, color: colors[i % colors.length] }));
            if (!projects.length) return null;
            return (
              <div className="enter mb-4 grid gap-2 sm:grid-cols-2">
                <ActivityChart title="Task beres / hari" data={perDay} days={7} />
                <DonutChart title="Jenis garapan" segments={segs} />
              </div>
            );
          })()}
          </>
        )}
        {/* ===== SETELAN ===== */}
        {tab === "setelan" && (
          <div className="enter space-y-4 md:mx-auto md:max-w-3xl">
            {/* sub-tab Setelan: Umum | Gate (10 Des) */}
            <div className="flex gap-1.5">
              {([["umum", "⚙️ Umum"], ["gate", "🔒 Gate"]] as const).map(([k, l]) => (
                <button key={k} onClick={() => setStTab(k)}
                  className={`rounded-lg border px-3 py-1.5 text-xs active:scale-95 ${stTab === k ? "border-moss/50 bg-moss/10 text-moss" : "border-line text-dim"}`}>{l}</button>
              ))}
            </div>
            {stTab === "gate" ? (
              <section className="rounded-xl border border-line bg-panel p-4">
                <h2 className="mb-1 text-sm font-semibold">Gate airdrop-agent</h2>
                <p className="mb-3 text-xs text-dim">Berapa banyak aksi yang minta ACC. Ditulis ke .env aa — berlaku tanpa restart.</p>
                <div className="mb-3 rounded-lg border border-line bg-base px-3 py-2 text-[11px]">
                  aktif sekarang: <b className={gateLive?.scope === "mati" ? "text-alert" : gateLive?.scope === "semua" ? "text-moss" : ""}>{gateLive?.scope ?? "…"}</b>
                  {gateLive?.scope === "mati" && <span className="text-alert"> — permit &amp; tx mainnet lolos tanpa ACC</span>}
                </div>
                {([
                  ["mainnet", "Mainnet saja (aman, rekomendasi)", "tx/deploy/permit mainnet minta ACC. Testnet & connect bebas."],
                  ["semua", "Semua aksi (perilaku lama)", "connect origin asing + permit non-mainnet ikut minta ACC."],
                  ["mati", "Mati — nol gate", "TIDAK minta ACC sama sekali. Mode safe tetap mengunci semua."],
                ] as const).map(([v, t, d]) => (
                  <label key={v} className={`mb-1.5 flex cursor-pointer items-start gap-2 rounded-lg border px-3 py-2 ${gatePick === v ? "border-moss/50 bg-moss/5" : "border-line"}`}>
                    <input type="radio" name="gate_scope" value={v} checked={gatePick === v}
                      onChange={() => setGatePick(v)} className="mt-0.5 h-4 w-4 accent-[#00c805]" />
                    <span className="text-xs"><b>{t}</b><br /><span className="text-dim">{d}</span></span>
                  </label>
                ))}
                <button
                  onClick={async () => {
                    if (!gatePick) return;
                    setGateBusy(true);
                    try {
                      const r = await fetch("/api/settings/gate", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ aa_gate_scope: gatePick }) }).then((x) => x.json());
                      setGateLive({ scope: r.scope, switches: r.switches });
                      say(r.ok ? `🔒 gate = ${r.scope} (tersinkron ke .env aa)` : `⚠️ ${r.error ?? r.sync?.why ?? "gagal sinkron"}`);
                    } catch { say("⚠️ fetch gagal"); }
                    setGateBusy(false);
                  }}
                  disabled={gateBusy || !gatePick}
                  className="mt-2 w-full rounded-lg border border-moss/50 bg-moss/10 px-4 py-2.5 text-xs font-semibold text-moss active:scale-95 disabled:opacity-50">
                  {gateBusy ? "⏳ menerapkan…" : "✅ Terapkan"}
                </button>
                <p className="mt-2 text-[10px] text-dim">Kunci yang tetap jalan apa pun scope: nilai TX (check_value), allow_mainnet:false, scam_check=bad, origin CLI, killswitch.</p>
              </section>
            ) : (<>
            {/* USERBOT */}
            <section className="rounded-xl border border-line bg-panel p-4">
              <h2 className="mb-1 text-sm font-semibold">Akun Telegram</h2>
              <p className="mb-3 text-xs text-dim">Userbot pembaca grup. Login sekali — sesi tersimpan.</p>
              {tgState?.loggedIn ? (
                <div className="flex flex-wrap gap-2">
                  <button onClick={async () => { setScanning(true); const r = await fetch("/api/tg-user/archive", { method: "POST" }).then((x) => x.json()); setScanning(false); say(r.ok ? `📜 history masuk (+${r.newMessages})` : `⚠️ ${r.error ?? "gagal"}`); }} disabled={scanning}
                    className="rounded-lg border border-line px-4 py-2 text-xs active:scale-95 disabled:opacity-50">
                    {scanning ? "narik history… (beberapa menit)" : "Tarik history grup (deep scan)"}
                  </button>
                  <button onClick={async () => { if (await fetch("/api/tg-user/login", { method: "DELETE" }).then((x) => x.json())) { say("userbot logout"); setTgState({ configured: true, loggedIn: false }); load(); } }}
                    className="rounded-lg border border-line px-4 py-2 text-xs text-dim active:scale-95">Logout</button>
                </div>
              ) : (
                <form className="flex flex-wrap items-center gap-2"
                  onSubmit={async (e) => {
                    e.preventDefault();
                    const body = loginForm.step === 1 ? { phone: loginForm.phone } : loginForm.step === 2 ? { phone: loginForm.phone, code: loginForm.code } : { phone: loginForm.phone, password: loginForm.password };
                    const r = await fetch("/api/tg-user/login", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }).then((x) => x.json());
                    if (r.step === "code_sent") { setLoginForm({ ...loginForm, step: 2 }); say("kode dikirim — cek chat Telegram (bukan bot)"); }
                    else if (r.step === "password_needed") { setLoginForm({ ...loginForm, step: 3 }); say("akun 2FA — isi password cloud"); }
                    else if (r.ok) { say("✅ nyambung"); setTgState({ configured: true, loggedIn: true }); setLoginForm({ phone: "", code: "", password: "", step: 1 }); load(); }
                    else say(`⚠️ ${r.error ?? "gagal"}`);
                  }}>
                  <input value={loginForm.phone} onChange={(e) => setLoginForm({ ...loginForm, phone: e.target.value })} placeholder="+628…" disabled={loginForm.step > 1}
                    className="w-32 rounded-lg border border-line bg-base px-3 py-2 font-mono text-sm outline-none focus:border-signal/60" />
                  {loginForm.step === 2 && <input value={loginForm.code} onChange={(e) => setLoginForm({ ...loginForm, code: e.target.value })} placeholder="kode OTP" className="w-24 rounded-lg border border-line bg-base px-3 py-2 font-mono text-sm" />}
                  {loginForm.step === 3 && <input type="password" value={loginForm.password} onChange={(e) => setLoginForm({ ...loginForm, password: e.target.value })} placeholder="password 2FA" className="w-36 rounded-lg border border-line bg-base px-3 py-2 text-sm" />}
                  <button className="rounded-lg border border-line px-4 py-2 text-xs active:scale-95">{loginForm.step === 1 ? "Kirim kode" : loginForm.step === 2 ? "Verifikasi" : "Masuk"}</button>
                </form>
              )}
            </section>

            {/* JELAJAH CHAT */}
            <section className="rounded-xl border border-line bg-panel p-4">
              <h2 className="mb-1 text-sm font-semibold">Jelajah chat akun</h2>
              <p className="mb-3 text-xs text-dim">Semua grup/channel yang kamu join — nyalakan monitor langsung dari daftar.</p>
              <div className="flex flex-wrap gap-2">
                <button onClick={async () => { setDlgBusy(true); const r = await fetch("/api/tg-user/dialogs").then((x) => x.json()).catch(() => null); setDlgBusy(false); if (r?.dialogs) setDialogs(r.dialogs); else say(`⚠️ ${r?.error ?? "gagal muat"}`); }} disabled={dlgBusy}
                  className="rounded-lg border border-line px-4 py-2 text-xs active:scale-95 disabled:opacity-50">
                  {dlgBusy ? "memuat…" : dialogs ? "Muat ulang" : "Muat daftar chat"}
                </button>
                {dialogs && <input value={dlgQuery} onChange={(e) => setDlgQuery(e.target.value)} placeholder="cari chat…" className="flex-1 rounded-lg border border-line bg-base px-3 py-2 text-sm outline-none focus:border-signal/60" />}
              </div>
              {dialogs && (
                <>
                  <p className="mt-2 font-mono text-[10px] text-dim">{dialogs.filter((d) => d.monitored).length} dari {dialogs.length} dimonitor</p>
                  <ul className="mt-2 max-h-80 space-y-1.5 overflow-y-auto">
                    {dialogs
                      .filter((d) => !dlgQuery.trim() || `${d.title} ${d.username ?? ""}`.toLowerCase().includes(dlgQuery.trim().toLowerCase()))
                      .sort((a, b) => Number(b.monitored) - Number(a.monitored) || a.title.localeCompare(b.title))
                      .map((d) => (
                        <li key={`${d.kind}:${d.id ?? d.title}`} className="flex items-center gap-2 rounded-lg border border-line bg-base px-3 py-2 text-xs">
                          <span className={`font-mono text-[9px] uppercase ${d.monitored ? "text-moss" : "text-dim"}`}>{d.monitored ? "●" : d.kind === "dm" ? "dm" : d.kind === "supergroup" ? "grp" : d.kind.slice(0, 4)}</span>
                          <span className="min-w-0 flex-1 truncate">{d.title}{d.username && <span className="ml-1 font-mono text-[10px] text-dim">@{d.username}</span>}</span>
                          {d.participants != null && d.kind !== "dm" && <span className="font-mono text-[10px] text-dim">{d.participants.toLocaleString("id-ID")}</span>}
                          {d.id && (
                            <button onClick={async () => {
                              if (d.monitored) { if (await post("/api/monitored-chats", { action: "remove", key: d.id as string })) { say(`${d.title} berhenti dimonitor`); setDialogs((ds) => ds?.map((x) => x.id === d.id ? { ...x, monitored: false } : x) ?? null); load(); } }
                              else if (await post("/api/monitored-chats", { action: "add", key: d.id as string, title: d.title })) { say(`${d.title} dimonitor`); setDialogs((ds) => ds?.map((x) => x.id === d.id ? { ...x, monitored: true } : x) ?? null); load(); }
                            }} disabled={dlgBusy} className={`shrink-0 font-mono text-[11px] ${d.monitored ? "text-dim" : "text-signal"} active:scale-95`}>
                              {d.monitored ? "berhenti" : "monitor"}
                            </button>
                          )}
                        </li>
                      ))}
                  </ul>
                </>
              )}
            </section>

            <section className="rounded-xl border border-line bg-panel p-4">
              <h2 className="mb-1 text-sm font-semibold">Grup dipantau</h2>
              <p className="mb-3 text-xs text-dim">Kartu cuma lahir dari chat di daftar ini ({chats.length}).</p>
              <form className="mb-3 flex gap-2"
                onSubmit={async (e) => {
                  e.preventDefault();
                  if (!newKey.trim()) return;
                  if (await post("/api/monitored-chats", { action: "add", key: newKey.trim() })) { setNewKey(""); load(); }
                }}>
                <input value={newKey} onChange={(e) => setNewKey(e.target.value)} placeholder="username tanpa @ / id grup"
                  className="flex-1 rounded-lg border border-line bg-base px-3 py-2 text-sm outline-none focus:border-signal/60" />
                <button className="rounded-lg bg-signal px-4 text-sm font-semibold text-base active:scale-95">Tambah</button>
              </form>
              {chats.map((c, i) => (
                <div key={c.key} className="enter flex items-center justify-between gap-2 rounded-lg border border-line bg-base px-3.5 py-2 text-sm"
                  style={{ animationDelay: `${i * 40}ms` }}>
                  <span className="min-w-0 flex-1 truncate">{c.title} <span className="font-mono text-xs text-dim">{c.key}</span></span>
                  {confirmChat === c.key ? (
                    <span className="flex shrink-0 items-center gap-1.5">
                      <button onClick={() => post("/api/monitored-chats", { action: "remove", key: c.key }).then(() => { setConfirmChat(null); load(); })}
                        className="flex h-9 items-center rounded-lg bg-alert px-3 text-[11px] font-semibold text-base active:scale-95">yakin</button>
                      <button onClick={() => setConfirmChat(null)}
                        className="flex h-9 items-center rounded-lg border border-line px-3 text-[11px] text-dim active:scale-95">batal</button>
                    </span>
                  ) : (
                    <button onClick={() => setConfirmChat(c.key)}
                      className="flex h-9 min-w-11 shrink-0 items-center justify-center rounded-lg px-2 text-[11px] text-alert active:scale-95">hapus</button>
                  )}
                </div>
              ))}
            </section>

            <section className="rounded-xl border border-line bg-panel p-4">
              <h2 className="mb-1 text-sm font-semibold">Notifikasi</h2>
              <p className="mb-3 text-xs text-dim">Tes jalur kartu tier S/A ke Telegram kamu.</p>
              <button onClick={async () => {
                for (const [k, lb] of [["plain", "polos"], ["digest", "digest"], ["garapan", "pengingat"]] as const) {
                  const r = await fetch(`/api/telegram/test?kind=${k}`, { method: "POST" });
                  if (k === "plain") say(r.ok ? `🔔 tes ${lb} terkirim — cek chat` : `⚠️ gagal — cek token bot`);
                }
                say("🔔 3 tes terkirim — cek chat");
              }} className="rounded-lg border border-line px-4 py-2 text-xs active:scale-95">Kirim tes (3 rasa)</button>
            </section>

            {/* MODE AA — kontrol semi/auto + status live + driver (fitur #11, A8-A9) */}
            <ModeAaPanel say={say} />

            {/* EXECUTOR AA DIPINDAH ke tab Agent (F10c — biar terkumpul satu) */}

            <section className="rounded-xl border border-line bg-panel p-4">
              <h2 className="mb-1 text-sm font-semibold">LLM (jalur agent)</h2>
              <p className="mb-3 text-xs text-dim">Nol LLM di app (K2) — yang menyala di sini dipakai agent saat memperkaya kartu &amp; digest. Mati = kartu tetap terbit.</p>
              {llm["llm_breaker_fails"] && llm["llm_breaker_fails"] !== "0" ? (
                <div className="mb-2 flex items-center justify-between rounded-lg border border-alert/50 bg-alert/10 px-3 py-2">
                  <span className="text-xs text-alert">⚡ breaker AKTIF ({llm["llm_breaker_fails"]} fail)</span>
                  <button onClick={() => post("/api/settings/llm", { llm_breaker_fails: "0" }).then(load)}
                    className="rounded bg-alert px-3 py-1 text-[11px] font-semibold text-base active:scale-95">Reset</button>
                </div>
              ) : null}
              {(() => {
                const keys: Array<{ k: string; label: string }> = [
                  { k: "llm_enabled", label: "LLM aktif" },
                  { k: "llm_func_enrich", label: "Fact-check kartu S/A" },
                  { k: "llm_func_digest_insight", label: "Insight digest harian" },
                  { k: "llm_func_missions", label: "Generate misi (F6a)" },
                  { k: "llm_func_eval", label: "Evaluasi tier kartu B (F6b)" },
                ];
                return keys.map((f) => (
                  <label key={f.k} className="flex cursor-pointer items-center justify-between rounded-lg px-1 py-1.5 text-sm hover:bg-panel2">
                    {f.label}
                    <input type="checkbox" checked={llm[f.k] === "1"} onChange={(e) => post("/api/settings/llm", { [f.k]: e.target.checked ? "1" : "0" }).then(load)}
                      className="h-4 w-4 accent-[#00c805]" />
                  </label>
                ));
              })()}
              {/* provider + model — dibaca semua cron hat-* (eval/missions/enrich) */}
              <div className="mt-3 space-y-2 border-t border-line pt-3">
                <label className="block">
                  <span className="text-xs text-dim">Provider</span>
                  <select value={llm["llm_provider"] ?? "provider-a"}
                    onChange={(e) => post("/api/settings/llm", { llm_provider: e.target.value, llm_model: "" }).then(load)}
                    className="mt-1 w-full rounded-lg border border-line bg-base px-3 py-2 text-sm">
                    <option value="provider-a">provider-a (api.example.com)</option>
                    <option value="provider-d">provider-d (api-vault.com)</option>
                    <option value="provider-b">provider-b (api2.example.com)</option>
                  </select>
                </label>
                <label className="block">
                  <span className="text-xs text-dim">Model (reasoning — max_tokens dijaga cron)</span>
                  <select value={llm["llm_model"] ?? ""}
                    onChange={(e) => post("/api/settings/llm", { llm_model: e.target.value }).then(load)}
                    className="mt-1 w-full rounded-lg border border-line bg-base px-3 py-2 font-mono text-xs">
                    <option value="">— pilih model —</option>
                    {(() => {
                      const prov = llm["llm_provider"] ?? "provider-a";
                      let live: string[] = [];
                      try {
                        const a = JSON.parse(llm[`llm_models:${prov}`] ?? "[]");
                        if (Array.isArray(a)) live = a.map(String);
                      } catch { /* katalog belum diambil cron → pakai cadangan */ }
                      return live.length ? live : (prov === "provider-d"
                      ? ["Reasoner-Unlimited", "DeepSeek-V4-Flash-0731", "MiniMax-M2.7", "GLM-5.3-Flash"]
                      : prov === "provider-b"
                      ? ["100%", "auto", "beam", "deepseek-unrestricted", "deepseek-v4-flash", "deepseek-v4.1-flash", "deepseek-v4.1-flash-1017", "deepseek-v4.1-flash-1M", "dots-3-note-preview", "ernie-5.5-flash-preview", "ernie-unrestricted", "gemini-3.8-flash", "gemini-4-hydrogen-sonar", "glm-4.7-flash", "glm-5.3-flash", "grok-4.6", "grok-4.7", "grok-unrestricted", "hy4-flash", "hy4-flash-unrestricted", "ig", "laguna-xs-2.1", "minimax-m2.7", "ministral-14b-2512", "ministral-3b-2512", "ministral-8b-2512", "nemotron-3-ultra-550b-a55b", "nemotron-3-ultra-unrestricted", "nemotron-3.5-lightning", "nemotron-3.5-super-vl", "nex-n2.6", "north-mini-code", "qwen-unrestricted", "qwen3.8-27b", "sensenova-6.8-flash", "sensenova-6.8-flash-lite", "sensenova-flash-lite-unrestricted", "sensenova-flash-unrestricted", "solar-mini4", "solar-pro4", "solar-unrestricted", "step-3.7-flash", "step-3.7-unrestricted", "step-5-preview", "step-5-unrestricted"]
                      : ["DeepSeek-V4.1-Flash", "DeepSeek-V4-Flash-0731", "DeepSeek-V4.1-Flash-1017-UNCENSORED", "DeepSeek-V4-Flash-0731-UNCENSORED", "GLM-5.3-Flash", "GLM-5.3-Flash-UNCENSORED", "nemotron-3-ultra", "nemotron-3-ultra-UNCENSORED", "nemotron-3.5-super-vl", "nemotron-3-nano-omni-30b-a3b-reasoning", "ling-3.2-flash", "step-5-preview", "step-5-preview-UNCENSORED", "MiniMax-M2.7", "Beam-1.0-501B-A23B", "Beam-1.0-501B-A23B-UNCENSORED", "Claude-opus-5.5", "Claude-5-sonnet", "Claude-Haiku-5.5", "GPT-5.5", "GPT-5.6-terra", "GPT-6-Luna", "GPT-6-Sol", "ernie-5.5-flash-preview", "flint-v1.0", "muse-glimmer-30b", "muse-spark-open", "particle-1", "sensenova-6.8-flash", "sensenova-6.8-flash-lite", "gpt-oss-20b", "lfm-3-1.7b", "mistral-nemo-instruct-2407", "claude-5-opus", "Claude-opus-4", "Claude-sonnet-4", "GPT-4", "GPT-4-turbo"]
                    );
                    })().map((m) => (
                      <option key={m} value={m}>{m}</option>
                    ))}
                  </select>
                  <span className="mt-1 block text-[10px] text-dim">dipakai hat-eval · hat-missions · hat-enrich (berlaku tick berikutnya) · endpoint provider dipasang saat chain provider diaktifkan</span>
                </label>
                {/* tombol aksi — UJI = probe LLM nyata; JALANKAN = eksekusi cron terkait sekali sekarang */}
                <div className="flex flex-wrap items-center gap-2 pt-1">
                  <button
                    onClick={async () => {
                      setLlmTest({ busy: true });
                      try {
                        const r = await fetch("/api/settings/llm-test", { method: "POST" }).then((x) => x.json());
                        setLlmTest({ done: r });
                      } catch { setLlmTest({ done: { verdict: "RUSAK", error: "fetch gagal" } }); }
                    }}
                    disabled={llmTest?.busy}
                    className="rounded-lg border border-line bg-base px-3 py-2 min-h-9 text-[11px] font-semibold active:scale-95 disabled:opacity-50">
                    {llmTest?.busy ? "⏳ ngetes…" : "🧪 Uji koneksi"}
                  </button>
                  {(["enrich", "missions", "eval"] as const).map((fn) => (
                    <button key={fn}
                      onClick={async () => {
                        // async job: POST mulai, lalu poll GET tiap 2s sampai .rc muncul (maks 10 menit)
                        if (llmPoll.current) clearInterval(llmPoll.current); // poll lama jangan nyangkut
                        setLlmTest({ busy: true, run: fn, elapsed: 0 });
                        const t0 = Date.now();
                        try {
                          await fetch("/api/settings/llm-run", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ fn }) });
                        } catch { setLlmTest({ done: { run: fn, ok: false, output: "fetch gagal" } }); return; }
                        let ticks = 0;
                        const iv = setInterval(async () => {
                          ticks += 1;
                          let st: { running?: boolean; ok?: boolean; output?: string } = {};
                          try { st = await fetch(`/api/settings/llm-run?fn=${fn}`).then((x) => x.json()); } catch { /* jaringan goyang = coba lagi */ }
                          if (st.running && ticks < 300) {
                            setLlmTest({ busy: true, run: fn, elapsed: Math.round((Date.now() - t0) / 1000) });
                            return;
                          }
                          clearInterval(iv);
                          setLlmTest({ done: { run: fn, ok: !!st.ok, output: st.output ?? (ticks >= 300 ? "timeout 10 menit" : "gagal tanpa output") } });
                          load();
                        llmPoll.current = iv;
                        }, 2000);
                      }}
                      disabled={llmTest?.busy}
                      className="rounded-lg border border-line bg-base px-3 py-2 min-h-9 text-[11px] active:scale-95 disabled:opacity-50">
                      {llmTest?.busy && llmTest?.run === fn ? `⏳ ${fn} ${llmTest?.elapsed ?? 0}s` : `▶ Jalankan ${fn}`}
                    </button>
                  ))}
                </div>
                {llmTest?.done && (
                  <div className={`rounded-lg border px-3 py-2 text-[11px] ${llmTest.done.verdict === "SIAP" ? "border-moss/50 bg-moss/10 text-moss" : "border-line bg-panel2 text-dim"}`}>
                    {llmTest.done.verdict && (
                      <div className="font-semibold">
                        {llmTest.done.verdict === "SIAP" ? "✅ SIAP" : "❌ RUSAK"} — {llmTest.done.provider}/{llmTest.done.model} · {llmTest.done.latency_s}s
                        {llmTest.done.fallback_dipakai ? " (fallback!)" : ""}
                      </div>
                    )}
                    {llmTest.done.run && (
                      <div>
                        {llmTest.done.run}: {llmTest.done.ok ? "✅ selesai" : "⚠️ exit non-zero"}
                        <pre className="mt-1 max-h-32 overflow-auto whitespace-pre-wrap font-mono text-[10px]">{llmTest.done.output}</pre>
                      </div>
                    )}
                  </div>
                )}
              </div>
            </section>

            

            

            {/* AA LLM — LLM khusus airdrop-agent (GRIND_* .env aa), disinkron dari sini */}
            {(() => {
              const aaProv = llm["aa_llm_provider"] ?? "provider-d";
              const aaModels = (() => {
                try { const a = JSON.parse(llm[`llm_models:${aaProv}`] ?? "[]"); if (Array.isArray(a)) return a.map(String); } catch {}
                return aaProv === "provider-d" ? ["Reasoner-Unlimited", "DeepSeek-V4-Flash-0731", "MiniMax-M2.7", "GLM-5.3-Flash"]
                  : aaProv === "provider-b" ? ["deepseek-v4-flash", "deepseek-v4.1-flash", "nemotron-3-ultra-unrestricted"]
                  : ["DeepSeek-V4.1-Flash", "DeepSeek-V4-Flash-0731", "GLM-5.3-Flash"];
              })();
              return (
                <section className="rounded-xl border border-line bg-panel p-4">
                  <h2 className="mb-1 text-sm font-semibold">AA LLM (airdrop-agent)</h2>
                  <p className="mb-3 text-xs text-dim">Dipakai airdrop-agent: chat (humanize), radar classifier, custom step. Sinkron ke .env aa via cron.</p>
                  <label className="flex cursor-pointer items-center justify-between rounded-lg px-1 py-1.5 text-sm hover:bg-panel2">
                    AA LLM aktif
                    <input type="checkbox" checked={(llm["aa_llm_enabled"] ?? "0") === "1"}
                      onChange={(e) => post("/api/settings/llm", { aa_llm_enabled: e.target.checked ? "1" : "0" }).then(load)}
                      className="h-4 w-4 accent-[#00c805]" />
                  </label>
                  <div className="mt-2 space-y-2">
                    <label className="block">
                      <span className="text-xs text-dim">Provider AA</span>
                      <select value={aaProv}
                        onChange={(e) => post("/api/settings/llm", { aa_llm_provider: e.target.value, aa_llm_model: "" }).then(load)}
                        className="mt-1 w-full rounded-lg border border-line bg-base px-3 py-2 text-sm">
                        <option value="provider-d">provider-d (api-vault.com)</option>
                        <option value="provider-a">provider-a (api.example.com)</option>
                        <option value="provider-b">provider-b (api2.example.com)</option>
                      </select>
                    </label>
                    <label className="block">
                      <span className="text-xs text-dim">Model AA (reasoning — max_tokens 1024+)</span>
                      <select value={llm["aa_llm_model"] ?? ""}
                        onChange={(e) => post("/api/settings/llm", { aa_llm_model: e.target.value }).then(load)}
                        className="mt-1 w-full rounded-lg border border-line bg-base px-3 py-2 text-sm">
                        <option value="">— pilih model —</option>
                        {aaModels.map((m) => <option key={m} value={m}>{m}</option>)}
                      </select>
                    </label>
                    <div className="mt-1 rounded-lg border border-line px-1 py-1">
                      <div className="px-1 py-1 text-[10px] uppercase tracking-wide text-dim">Fungsi LLM (matikan per jalur)</div>
                      {([["chat", "Chat / humanize"], ["radar", "Radar classifier"], ["step", "Step fix (klik)"], ["dsl", "DSL quest"]] as const).map(([k, l]) => (
                        <label key={k} className="flex cursor-pointer items-center justify-between rounded px-1 py-1 text-xs hover:bg-panel2">
                          {l}
                          <input type="checkbox"
                            checked={(gateLive?.switches?.[k] ?? llm[`aa_llm_${k}`] ?? "1") === "1"}
                            onChange={async (e) => {
                              const v = e.target.checked ? "1" : "0";
                              const r = await fetch("/api/settings/gate", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ [`aa_llm_${k}`]: v }) }).then((x) => x.json()).catch(() => ({}));
                              setGateLive({ scope: r.scope ?? gateLive?.scope, switches: r.switches });
                              setLlm((prev) => ({ ...prev, [`aa_llm_${k}`]: v }));
                              say(r.ok ? `${l}: ${v === "1" ? "aktif" : "mati"}` : "⚠️ gagal sinkron");
                            }}
                            className="h-4 w-4 accent-[#00c805]" />
                        </label>
                      ))}
                    </div>
                    <button
                      onClick={async () => {
                        setLlmTest({ busy: true });
                        try {
                          const r = await fetch("/api/settings/aa-llm-test", { method: "POST" }).then((x) => x.json());
                          setLlmTest({ done: r });
                        } catch { setLlmTest({ done: { verdict: "RUSAK", error: "fetch gagal" } }); }
                      }}
                      disabled={llmTest?.busy}
                      className="mt-1 rounded-lg border border-line bg-base px-4 py-2 min-h-9 text-[11px] font-semibold active:scale-95 disabled:opacity-50">
                      {llmTest?.busy ? "⏳ ngetes AA…" : "🧪 Uji koneksi AA"}
                    </button>
                    {llmTest?.done && llmTest.done.provider && (
                      <div className={`rounded-lg border px-3 py-2 text-[11px] ${llmTest.done.verdict === "SIAP" ? "border-moss/50 bg-moss/10 text-moss" : "border-alert/50 bg-alert/10 text-alert"}`}>
                        <div className="font-semibold">{llmTest.done.verdict === "SIAP" ? "✅ SIAP" : "❌ RUSAK"} — {llmTest.done.provider}/{String(llmTest.done.model ?? "")} · {String((llmTest.done as Record<string, unknown>).dt ?? llmTest.done.latency_s ?? "?")}s</div>
                        <div className="mt-1 truncate">{String((llmTest.done as Record<string, unknown>).reply ?? (llmTest.done as Record<string, unknown>).why ?? llmTest.done.error ?? "")}</div>
                      </div>
                    )}
                    <button
                      onClick={async () => {
                        setAaAll({ busy: true });
                        try {
                          const r = await fetch("/api/settings/aa-llm-test", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ all: true }) }).then((x) => x.json());
                          setAaAll({ done: r });
                        } catch { setAaAll({ done: { verdict: "RUSAK", error: "fetch gagal" } }); }
                      }}
                      disabled={aaAll?.busy}
                      className="mt-1 ml-1 rounded-lg border border-line bg-base px-4 py-2 min-h-9 text-[11px] font-semibold active:scale-95 disabled:opacity-50">
                      {aaAll?.busy ? "⏳ uji 4 jalur…" : "🧪 Uji semua fungsi"}
                    </button>
                    {aaAll?.done && Array.isArray((aaAll.done as { rows?: unknown[] }).rows) && (
                      <div className="mt-1 space-y-1 rounded-lg border border-line px-3 py-2 text-[11px]">
                        {((aaAll.done as { rows: Array<{ func: string; state: string; ms?: number; detail?: string }> }).rows).map((r) => (
                          <div key={r.func} className="flex items-start justify-between gap-2">
                            <span className="font-mono">{r.func}</span>
                            <span className={r.state === "SIAP" ? "text-moss" : r.state === "OFF" ? "text-dim" : "text-alert"}>
                              {r.state}{r.ms ? ` · ${(r.ms / 1000).toFixed(1)}s` : ""}
                            </span>
                          </div>
                        ))}
                        <div className="pt-1 text-[10px] text-dim">{String((aaAll.done as { dt?: number }).dt ?? "?")}s total · {String((aaAll.done as { prov?: string }).prov ?? "")}/{String((aaAll.done as { model?: string }).model ?? "")}</div>
                      </div>
                    )}
                  </div>
                </section>
              );
            })()}

            {/* KEAMANAN — cabut cookie 30 hari tanpa mengganti PIN */}
            <section className="rounded-xl border border-line bg-panel p-4">
              <h2 className="mb-1 text-sm font-semibold">Keamanan</h2>
              <p className="mb-3 text-xs text-dim">
                Cookie login umurnya 30 hari. Kalau HP atau browser hilang, cabut semua sesi di
                sini — PIN tidak berubah, Mini App masuk lagi otomatis.
              </p>
              <button
                onClick={async () => {
                  if (!revokeArm) {
                    setRevokeArm(true);
                    setTimeout(() => setRevokeArm(false), 5000);
                    return;
                  }
                  setRevokeArm(false);
                  const r = await fetch("/api/auth/revoke", { method: "POST" })
                    .then((x) => x.json())
                    .catch(() => ({}));
                  if (r.ok) window.location.href = "/login";
                  else say(`⚠️ ${r.error ?? "gagal mencabut"}`);
                }}
                className={
                  revokeArm
                    ? "rounded-lg border border-alert/60 bg-alert/10 px-4 py-2 text-xs font-semibold text-alert active:scale-95"
                    : "rounded-lg border border-line px-4 py-2 text-xs active:scale-95"
                }
              >
                {revokeArm ? "Yakin? Klik sekali lagi" : "Keluar semua sesi"}
              </button>
            </section>
            </>)}
          </div>
        )}

        {/* ===== AGENT — Semi / Auto ===== */}
        {tab === "agent" && (
          <div className="enter space-y-3">
            <div className="flex gap-2">
              {(["semi", "daily", "auto"] as const).map((m) => (
                <button key={m} onClick={() => setAgentMode(m)}
                  className={`flex-1 rounded-lg px-4 py-2 text-sm font-semibold active:scale-95 ${agentMode === m ? "bg-moss/20 text-moss" : "bg-panel2 text-dim"}`}>
                  {m === "semi" ? "~ Semi Auto" : m === "daily" ? "⏱ Daily" : "🤖 Auto Pilot"}
                </button>
              ))}
            </div>
            {agentMode === "semi" ? <AgentTab /> : agentMode === "daily" ? (
              <div className="space-y-3">
                {/* eksekutor lane harian di paling atas: antrean yang benar-benar dijalankan hat-exec */}
                <QueueLane lane="daily" />
                <AaDailyTab />
              </div>
            ) : <AgentAuto />}
          </div>
        )}

        {tab === "garapan" && (
          <div className="enter">
            <form className="mb-4 flex gap-2"
              onSubmit={async (e) => {
                e.preventDefault();
                if (!projUrl.trim()) return;
                if (await post("/api/projects", { url: projUrl.trim(), category: projCat })) {
                  setProjUrl(""); say("📦 project masuk"); load();
                }
              }}>
              <input value={projUrl} onChange={(e) => setProjUrl(e.target.value)} placeholder="Tempel link airdrop…"
                className="flex-1 rounded-lg border border-line bg-panel px-3 py-2 text-sm outline-none focus:border-signal/60" />
              <select value={projCat} onChange={(e) => setProjCat(e.target.value)} aria-label="Kategori"
                className="rounded-lg border border-line bg-panel px-2 text-sm">
                {CATS.map((c) => <option key={c} value={c}>{c}</option>)}
              </select>
              <button className="rounded-lg bg-signal px-4 text-sm font-semibold text-base active:scale-95">+</button>
            </form>

            {/* 10 Des: tiga baris chip → satu baris dropdown sejajar (bucket | jenis | status).
                jenis tetap multi-pilih (AND) lewat checkbox di dalam dropdown. */}
            <div className="mb-3 grid grid-cols-3 gap-2">
              <select value={gBucket} onChange={(e) => setGBucket(e.target.value as typeof gBucket)} aria-label="Kelompok garapan"
                className="h-9 min-w-0 rounded-lg border border-line bg-panel px-2 text-[11px]">
                {([["harian", "Harian"], ["sekali", "Sekali"], ["fase", "Fase"], ["selesai", "Selesai"], ["arsip", "Arsip"]] as const).map(([b, lb]) => (
                  <option key={b} value={b}>{lb} ({gCounts[b] ?? 0})</option>
                ))}
              </select>

              <details className="relative">
                <summary className="flex h-9 cursor-pointer list-none items-center justify-between gap-1 rounded-lg border border-line bg-panel px-2 text-[11px]">
                  <span className="truncate">{gJenis.size === 0 ? "jenis" : `${gJenis.size} jenis`}</span>
                  <span className="text-dim">▾</span>
                </summary>
                <div className="absolute z-20 mt-1 w-full rounded-lg border border-line bg-panel p-1 shadow-xl">
                  <button onClick={() => setGJenis(new Set())}
                    className={`w-full rounded px-2 py-1.5 text-left text-[11px] active:scale-95 ${gJenis.size === 0 ? "font-semibold text-signal" : "text-dim"}`}>jenis</button>
                  {GJENIS.map((j) => (
                    <label key={j.v} className="flex cursor-pointer items-center justify-between gap-2 rounded px-2 py-1.5 text-[11px] hover:bg-panel2">
                      <span className="truncate">{j.l}</span>
                      <input type="checkbox" checked={gJenis.has(j.v)}
                        onChange={() => setGJenis((st) => { const n = new Set(st); if (n.has(j.v)) n.delete(j.v); else n.add(j.v); return n; })}
                        className="h-4 w-4 shrink-0 accent-[#00c805]" />
                    </label>
                  ))}
                </div>
              </details>

              <select value={garFilter} onChange={(e) => setGarFilter(e.target.value as typeof garFilter)} aria-label="Status harian"
                disabled={gBucket !== "harian"}
                className="h-9 min-w-0 rounded-lg border border-line bg-panel px-2 text-[11px] disabled:opacity-40">
                {([["semua", "status"], ["nunggu", "⏳ belum"], ["beres", "✅ selesai"]] as const).map(([f, lb]) => (
                  <option key={f} value={f}>{lb}</option>
                ))}
              </select>
            </div>

            {loaded && projects.length === 0 && (
              <div className="enter mt-14 text-center text-dim">
                <p className="text-4xl">🎯</p>
                <p className="mt-3 text-sm">Kosong. Ambil dari Peluang, atau tempel link di atas.</p>
              </div>
            )}

            {/* Filter aktif tapi nol hasil — dulu layar putih tanpa penjelasan. */}
            {loaded && projects.length > 0 && gVisible.length === 0 && (
              <div className="enter mt-12 text-center text-dim">
                <p className="text-4xl">🔎</p>
                <p className="mt-3 text-sm">
                  Nol kartu untuk {[...gJenis].map((v) => GJENIS.find((j) => j.v === v)?.l ?? v).join(" atau ")}
                  {garFilter !== "semua" ? ` · ${garFilter === "beres" ? "✅ selesai" : "⏳ belum"}` : ""}
                  {qGar ? ` · cari "${qGar}"` : ""}.
                </p>
                <button onClick={() => { setGJenis(new Set()); setGarFilter("semua"); setQGar(""); }}
                  className="mt-4 rounded-lg border border-line px-4 py-2 text-xs text-ink active:scale-95">reset filter</button>
              </div>
            )}

            {projects.length > 6 && (
              <input value={qGar} onChange={(e) => setQGar(e.target.value)} placeholder="🔍 cari project/task…"
                className="mb-3 w-full rounded-lg border border-line bg-panel px-3 py-2 text-sm outline-none focus:border-signal/60" />
            )}

            {!loaded && (
              <div className="space-y-3" aria-hidden>
                {[0, 1, 2].map((i) => (
                  <div key={i} className="skeleton h-[132px] rounded-xl border border-line bg-panel" style={{ animationDelay: `${i * 90}ms` }} />
                ))}
              </div>
            )}

            <div className="md:grid md:grid-cols-2 md:items-start md:gap-3">
            {gVisible.map((p, i) => {
              const today = todayWIB();
              return (
                <article key={p.id} className={`enter mb-3 rounded-xl border border-line bg-panel p-4 md:mb-0 ${p.cron_error ? "border-alert/60" : ""}`} style={{ animationDelay: `${Math.min(i, 8) * 60}ms` }}>
                  {p.cron_error && (
                    <div className="mb-2.5 flex items-start gap-2 rounded-lg border border-alert/50 bg-alert/10 px-3 py-2">
                      <span className="shrink-0">🚨</span>
                      <span className="min-w-0 flex-1 text-[11px] leading-relaxed text-alert">
                        Cron gagal — {String(p.cron_error).slice(0, 120)}
                        <span className="block text-[10px] text-alert">notif hilang sendiri setelah cron sukses lagi</span>
                      </span>
                    </div>
                  )}
                  <div className="flex items-baseline justify-between gap-2">
                    <h2 className="text-[15px] font-semibold leading-snug">
                      {p.url ? <a href={`/project?id=${p.id}`} className="hover:text-link">{p.name} <span className="text-[10px] font-normal text-dim">detail ↗</span></a> : <a href={`/project?id=${p.id}`}>{p.name}</a>}
                    </h2>
                    <span className="flex shrink-0 flex-wrap items-center justify-end gap-1 font-mono text-[10px] uppercase tracking-wider">
                      <span className="rounded border border-line bg-base px-1.5 py-0.5 text-dim">{p.category || "other"}</span>
                      <span className="rounded border border-signal/40 bg-signal/10 px-1.5 py-0.5 text-signal">{BUCKET_LABEL[p.bucket ?? ""] ?? p.bucket}</span>
                    </span>
                  </div>
                  {p.phase && (
                    <p className="mt-1 text-[11px] text-signal">
                      {phaseEdit?.id === p.id ? (
                        <span className="flex flex-wrap items-center gap-1.5">
                          🧭
                          <input autoFocus value={phaseEdit.text} onChange={(e) => setPhaseEdit({ id: p.id, text: e.target.value })}
                            onKeyDown={(e) => {
                              if (e.key === "Escape") setPhaseEdit(null);
                              if (e.key === "Enter" && phaseEdit.text.trim()) {
                                post("/api/projects", { id: p.id, action: "phase", text: phaseEdit.text.trim() })
                                  .then(() => { say("🧭 fase diperbarui"); setPhaseEdit(null); load(); });
                              }
                            }}
                            className="w-40 rounded border border-signal/50 bg-base px-2 py-0.5 text-[11px] outline-none" />
                          <button onClick={async () => {
                            if (phaseEdit.text.trim()) {
                              if (await post("/api/projects", { id: p.id, action: "phase", text: phaseEdit.text.trim() })) { say("🧭 fase diperbarui"); setPhaseEdit(null); load(); }
                            }
                          }} className="tap text-[10px] text-link underline">simpan</button>
                        </span>
                      ) : (
                      <>
                      🧭 {p.phase}
                      {p.mode === "staged" && (
                        <button onClick={() => setPhaseEdit({ id: p.id, text: p.phase ?? "" })} className="tap ml-2 text-[10px] text-dim underline">ubah</button>
                      )}
                      </>
                      )}
                    </p>
                  )}
                  {/* badge chain dari prefix notes "[chain, chain] ..." (isi populate) */}
                  {p.notes?.startsWith("[") && (
                    <div className="mt-1.5 flex flex-wrap gap-1">
                      {(p.notes.match(/^\[([^\]]+)\]/)?.[1] ?? "").split(",").map((ch) => ch.trim()).filter(Boolean).map((ch) => (
                        <span key={ch} className="rounded border border-line bg-base px-1.5 py-0.5 font-mono text-[9px] font-bold uppercase tracking-wider text-signal">{ch}</span>
                      ))}
                    </div>
                  )}
                  {/* progress + streak (port v1) */}
                  <div className="mt-2.5">
                    <div className="relative h-1 overflow-hidden rounded-full border border-line/60 bg-base">
                      <div className="h-full rounded-full transition-all duration-500" style={{ width: `${p.done_pct}%`, background: p.all_done ? "var(--color-moss)" : "var(--color-signal)" }} />
                      {p.done_pct > 0 && <span key={p.done_pct} className="bar-sheen" aria-hidden />}
                    </div>
                    <p className="mt-1 font-mono text-[10px] text-dim">
                      {p.done_ratio} hari ini
                      {p.all_done && p.tasks.length > 0 && (
                        <span className="stamp-in ml-1 inline-block font-semibold text-moss">— beres ✓</span>
                      )}
                      {Number(p.streak) > 0 && (
                        <span className={`ml-1.5 font-bold text-warn ${Number(p.streak) >= 3 ? "streak-live" : ""}`}>×{p.streak}h</span>
                      )}
                    </p>
                  </div>
                  {/* heatmap aktivitas (port v1 A1) — cuma kalau pernah ada log */}
                  {Boolean(p.active_days?.length) && (
                    <div className="mt-2 flex items-center justify-between gap-2">
                      <Heatmap days={p.active_days ?? []} weeks={10} cell={5} />
                      <span className="shrink-0 font-mono text-[9px] text-dim">{p.active_days?.length} hari</span>
                    </div>
                  )}
                  {/* reff code */}
                  {reffEdit === p.id ? (
                    <div className="mt-2 flex gap-2">
                      <input autoFocus value={p.reff ?? ""} onChange={(e) => { setProjects((ps) => ps.map((x) => x.id === p.id ? { ...x, reff: e.target.value } : x)); }}
                        onKeyDown={async (e) => {
                          if (e.key === "Escape") setReffEdit(null);
                          if (e.key === "Enter") { if (await post("/api/projects", { id: p.id, action: "reff", url: p.reff })) { setReffEdit(null); say("reff tersimpan"); } }
                        }}
                        placeholder="Link reffal / kode referral — Enter simpan"
                        className="flex-1 rounded-lg border border-line bg-base px-3 py-1.5 font-mono text-xs outline-none focus:border-signal/60" />
                    </div>
                  ) : p.reff ? (
                    <button onClick={() => { navigator.clipboard.writeText(p.reff ?? "").then(() => say("reff dicopy")); }}
                      onDoubleClick={() => setReffEdit(p.id)}
                      className="mt-2 inline-flex max-w-full items-center gap-1.5 rounded-lg border border-line bg-base px-2.5 py-1.5 min-h-8 font-mono text-[11px] text-link" title="klik copy · dobel-klik edit">
                      🎟️ <span className="truncate">{p.reff}</span>
                    </button>
                  ) : (
                    <button onClick={() => setReffEdit(p.id)} className="tap mt-2 text-[11px] text-dim hover:text-link">+ reff</button>
                  )}
                  {/* tasks */}
                  <ul className="mt-3 space-y-1.5">
                    {p.tasks.map((t) => {
                      const doneAuto = Boolean((t as unknown as { auto_today?: number | null }).auto_today);
                      const done = t.freq === "once" ? Boolean(t.last_done_date) : t.last_done_date === today || doneAuto;
                      return taskEdit?.task.id === t.id ? (
                        <li key={t.id} className="flex flex-col gap-1.5 rounded-lg border border-signal/40 bg-base p-2">
                          <div className="flex gap-2">
                            <input autoFocus value={taskEdit.title} onChange={(e) => setTaskEdit({ ...taskEdit, title: e.target.value })}
                              onKeyDown={(e) => { if (e.key === "Escape") setTaskEdit(null); }}
                              placeholder="Judul task…"
                              className="min-w-0 flex-1 rounded-lg border border-signal/50 bg-base px-3 py-1.5 text-sm outline-none" />
                            <select value={t.freq} onChange={async (e) => { if (await post(`/api/tasks/${t.id}`, { freq: e.target.value }, "PATCH")) { load(); } }}
                              className="rounded-lg border border-line bg-panel px-2 text-xs">
                              <option value="daily">harian</option>
                              <option value="once">sekali</option>
                            </select>
                          </div>
                          <input value={taskEdit.link} onChange={(e) => setTaskEdit({ ...taskEdit, link: e.target.value })}
                            onKeyDown={(e) => { if (e.key === "Escape") setTaskEdit(null); }}
                            placeholder="Link (opsional)…"
                            className="w-full rounded-lg border border-line bg-base px-3 py-1.5 font-mono text-[11px] text-link outline-none focus:border-signal/60" />
                          <div className="flex justify-end gap-2">
                            <button onClick={() => setTaskEdit(null)} className="rounded-lg border border-line px-3 py-1.5 text-xs text-dim active:scale-95">Batal</button>
                            <button onClick={async () => {
                              if (await post(`/api/tasks/${t.id}`, { title: taskEdit.title.trim() || t.title, link: taskEdit.link.trim() || null }, "PATCH")) { setTaskEdit(null); load(); }
                            }} className="rounded-lg bg-signal px-3 py-1.5 text-xs font-semibold text-base active:scale-95">Simpan</button>
                          </div>
                        </li>
                      ) : (
                        <li key={t.id} className={`${leavingTask.includes(t.id) ? "task-out" : "task-in"}`}>
                          <div className={`group flex w-full items-center gap-2.5 rounded-lg px-2 py-1.5 text-[13px] transition-colors hover:bg-panel2 ${justToggled === t.id && done ? "row-flash" : ""}`}>
                            <button onClick={() => { setJustToggled(t.id); setTimeout(() => setJustToggled(null), 700); post("/api/tasks/toggle", { id: t.id }).then(load); }}
                              className="flex min-h-10 min-w-0 flex-1 items-center gap-2.5 text-left active:scale-[0.99]">
                              <span className={`cb ${justToggled === t.id ? "cb-on" : ""} flex h-4 w-4 shrink-0 items-center justify-center rounded border ${done ? "border-moss bg-moss text-base" : "border-dim/60"}`}>
                                {done ? (doneAuto ? "⚡" : (
                                  <svg viewBox="0 0 16 16" width="12" height="12" aria-hidden>
                                    <path className="tick" d="M3.2 8.4l3 3 6.4-7" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
                                  </svg>
                                )) : ""}
                              </span>
                              <span className={`task-t min-w-0 flex-1 truncate ${done ? "done" : ""}`}>{t.title}</span>
                              {t.link && <a href={t.link} target="_blank" rel="noreferrer" onClick={(e) => e.stopPropagation()} className="shrink-0 text-link" title={t.link}>↗</a>}
                              {t.freq === "once" && <span className="shrink-0 font-mono text-[10px] text-dim">sekali</span>}
                            </button>
                            <span className="flex shrink-0 gap-2 text-[11px] opacity-0 transition-opacity group-hover:opacity-100 max-[420px]:opacity-100">
                              <button onClick={() => setTaskEdit({ task: t, title: t.title, link: t.link ?? "" })} className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg text-[13px] text-dim hover:bg-panel2 hover:text-link" title="edit">✎</button>
                              <button onClick={async () => {
                                if (await fetch(`/api/tasks/${t.id}`, { method: "DELETE" }).then((x) => x.json())) {
                                  say("misi kehapus");
                                  setLeavingTask((l) => [...l, t.id]);
                                  setTimeout(() => { load(); setLeavingTask((l) => l.filter((x) => x !== t.id)); }, 160);
                                }
                              }} className="tap text-alert hover:text-alert/80" title="hapus">🗑</button>
                            </span>
                          </div>
                        </li>
                      );
                    })}
                  </ul>
                  {/* tambah task */}
                  {taskDraft?.pid === p.id ? (
                    <div className="mt-2 flex gap-2">
                      <input autoFocus value={taskDraft.title} onChange={(e) => setTaskDraft({ ...taskDraft, title: e.target.value })}
                        onKeyDown={async (e) => {
                          if (e.key === "Escape") setTaskDraft(null);
                          if (e.key === "Enter" && taskDraft.title.trim()) {
                            const m = taskDraft.title.trim().match(/(https?:\/\/\S+)/);
                            if (await post("/api/projects", { project_id: p.id, title: taskDraft.title.replace(/(https?:\/\/\S+)/, "").trim() || taskDraft.title.trim().slice(0, 40), freq: taskDraft.freq, link: m?.[1] ?? undefined })) { setTaskDraft(null); load(); }
                          }
                        }}
                        placeholder="Task (boleh sisip URL — otomatis jadi link) — Enter simpan"
                        className="flex-1 rounded-lg border border-line bg-base px-3 py-1.5 text-sm outline-none focus:border-signal/60" />
                      <select value={taskDraft.freq} onChange={(e) => setTaskDraft({ ...taskDraft, freq: e.target.value })}
                        className="rounded-lg border border-line bg-panel px-2 text-xs">
                        <option value="daily">harian</option>
                        <option value="once">sekali</option>
                      </select>
                    </div>
                  ) : (
                    <button onClick={() => setTaskDraft({ pid: p.id, title: "", freq: "daily" })}
                      className="tap mt-2.5 text-xs text-dim hover:text-link">+ task</button>
                  )}
                  <div className="mt-3 flex justify-end gap-3 text-xs">
                    {p.status === "active" ? (
                      <>
                        <button onClick={() => setConfirmUnGarap(p)} className="tap text-alert hover:text-alert/80">batalkan garapan</button>
                        <button onClick={() => post("/api/projects", { id: p.id, action: "done" }).then(() => { say("🏁 ditandai selesai"); load(); })} className="tap text-moss">selesai</button>
                        <button onClick={() => post("/api/projects", { id: p.id, action: "arsip" }).then(() => { say("📦 diarsip"); load(); })} className="tap text-dim">arsip</button>
                      </>
                    ) : (
                      // Selesai/Arsip: satu aksi yang masuk akal — pulihkan ke Garapan aktif.
                      <button onClick={() => post("/api/projects", { id: p.id, action: "restore" }).then(() => { say("♻️ dipulihkan"); load(); })} className="tap text-link">pulihkan</button>
                    )}
                  </div>
                </article>
              );
            })}
            </div>
          </div>
        )}

        {/* ===== PELUANG ===== */}
        {tab === "peluang" && (
          <>
            {!loaded && (
              <div className="space-y-3" aria-hidden>
                {[0, 1, 2].map((i) => (
                  <div key={i} className="skeleton h-[104px] rounded-xl border border-line bg-panel" style={{ animationDelay: `${i * 90}ms` }} />
                ))}
              </div>
            )}
            {loaded && visibleOpps.length === 0 && (
              <div className="enter mt-16 text-center text-dim">
                <p className="text-4xl">{oppView === "garap" ? "✅" : oppView === "acc" ? "🚀" : tierFilter !== "semua" || qOpp || typeFilter !== "semua" ? "🔎" : "🛰️"}</p>
                <p className="mt-3 text-sm">
                  {oppView === "garap"
                    ? "Nol kartu garap — semua sudah ditutup."
                    : oppView === "acc"
                      ? "Antrean exec kosong — kartu harus lulus 🧪 Validasi dulu (tab Agent)."
                    : tierFilter !== "semua" || qOpp || typeFilter !== "semua"
                      ? `Nol kartu untuk ${qOpp ? `pencarian "${qOpp}"` : ""}${qOpp && (tierFilter !== "semua" || typeFilter !== "semua") ? " + " : ""}${tierFilter !== "semua" ? `tier ${tierFilter}` : ""}${typeFilter !== "semua" ? `${qOpp || tierFilter !== "semua" ? " + " : ""}jenis ${typeFilter}` : ""}.`
                      : "Belum ada peluang baru — radar tetap jalan."}
                </p>
                {(tierFilter !== "semua" || qOpp || typeFilter !== "semua") && (
                  <button onClick={() => { setTierFilter("semua"); setQOpp(""); setTypeFilter("semua"); }}
                    className="mt-4 rounded-lg border border-line px-4 py-2 text-xs text-ink active:scale-95">reset filter</button>
                )}
              </div>
            )}
            {opps.length > 8 && (
              <input value={qOpp} onChange={(e) => setQOpp(e.target.value)} placeholder="🔍 cari kartu…"
                className="mb-3 w-full rounded-lg border border-line bg-panel px-3 py-2 text-sm outline-none focus:border-signal/60" />
            )}
            {/* F2-A: pemisah view — kartu baru vs kartu yang sudah digarap.
                Kartu garap dulu tak punya permukaan UI sama sekali. */}
            <div className="mb-3 grid grid-cols-3 gap-1 rounded-xl border border-line bg-panel p-1">
              {([["new", `Peluang (${opps.length})`], ["acc", `Antrean (${accCards.length})`], ["garap", `Garap (${garapCards.length})`]] as const).map(([v, label]) => (
                <button key={v} onClick={() => setOppView(v)}
                  className={`rounded-lg py-2 text-xs transition-colors ${oppView === v ? "bg-signal font-semibold text-base" : "text-dim hover:text-ink"}`}>
                  {label}
                </button>
              ))}
            </div>
            {/* Baris filter — satu card. Dropdown JENIS custom (bukan native select:
                iOS/Android render picker sendiri → pecah). Toggle + panel absolute.
                Notifikasi: klik di luar panel menutupnya (onMouseDown di bawah). */}
            <div className="mb-4 space-y-2 rounded-xl border border-line bg-panel p-2.5">
              <div className="relative">
                <button type="button" onClick={() => setTypeOpen((o) => !o)} aria-haspopup="listbox"
                  className={`flex h-10 w-full items-center justify-between gap-2 rounded-lg border px-3 text-xs transition-colors ${typeOpen ? "border-signal/70" : "border-line"} ${typeFilter === "semua" ? "text-ink" : "text-ink"}`}>
                  <span className="flex items-center gap-2">
                    {typeFilter !== "semua" && <span className="inline-block h-1.5 w-1.5 rounded-full bg-signal" />}
                    {TYPE_LABEL[typeFilter]}
                    {typeFilter !== "semua" && (
                      <span className="font-mono text-[10px] text-dim">
                        {opps.filter((x) => x.quest_type === typeFilter).length}
                      </span>
                    )}
                  </span>
                  <span className={`text-[10px] text-dim transition-transform ${typeOpen ? "rotate-180" : ""}`}>▾</span>
                </button>
                {typeOpen && (
                  <div role="listbox" className="absolute left-0 right-0 top-[calc(100%+4px)] z-30 max-h-72 overflow-y-auto rounded-xl border border-line bg-panel2 p-1.5 shadow-lg">
                    <button role="option" aria-selected={typeFilter === "semua"} onClick={() => { setTypeFilter("semua"); setTypeOpen(false); }}
                      className={`flex w-full items-center justify-between gap-2 rounded-lg px-3 py-2.5 text-left text-xs transition-colors ${typeFilter === "semua" ? "bg-signal/15 font-semibold text-signal" : "text-ink hover:bg-base"}`}>
                      <span className="flex items-center gap-2">🗂️ Semua jenis</span>
                      <span className="font-mono text-[10px] text-dim">{opps.length}</span>
                    </button>
                    {TYPE_GROUPS.map((g) => (
                      <div key={g.label}>
                        <p className="px-3 pb-1 pt-2.5 font-mono text-[9px] uppercase tracking-wider text-dim">{g.label}</p>
                        {g.items.map((it) => {
                          const n = opps.filter((x) => x.quest_type === it.v).length;
                          const active = typeFilter === it.v;
                          return (
                            <button key={it.v} role="option" aria-selected={active} onClick={() => { setTypeFilter(it.v); setTypeOpen(false); }}
                              className={`flex w-full items-center justify-between gap-2 rounded-lg px-3 py-2 text-left text-xs transition-colors ${active ? "bg-signal/15 font-semibold text-signal" : "text-ink hover:bg-base"}`}>
                              <span className="flex items-center gap-2">{active && <span className="inline-block h-1.5 w-1.5 rounded-full bg-signal" />}{it.l}</span>
                              <span className="font-mono text-[10px] text-dim">{n}</span>
                            </button>
                          );
                        })}
                      </div>
                    ))}
                  </div>
                )}
              </div>
              <div className="flex items-center gap-1.5">
                <div className="no-scrollbar flex flex-1 items-center gap-1 overflow-x-auto">
                  {(["semua", "S", "A", "B", "C"] as const).map((f) => (
                    <button key={f} onClick={() => setTierFilter(f)}
                      className={`shrink-0 rounded-lg px-2.5 py-1.5 text-[11px] transition-colors ${tierFilter === f ? "bg-signal/15 font-semibold text-signal" : "text-dim hover:text-ink"}`}>
                      {f === "semua" ? "semua" : `tier ${f}`}
                    </button>
                  ))}
                </div>
                <button onClick={() => { setTierFilter("update"); fetch("/api/updates").then((r) => r.json()).then((d) => d.ok && setUpdates(d.items)).catch(() => {}); }}
                  className={`shrink-0 rounded-lg border px-2.5 py-1.5 text-[11px] transition-colors ${tierFilter === "update" ? "border-signal bg-signal/10 font-semibold text-signal" : "border-line text-dim"}`}>
                  🔄 Update{updates?.length ? ` (${updates.reduce((n, u) => n + (u.updates as UpdateRec[]).length, 0)})` : ""}
                </button>
              </div>
            </div>
            {typeOpen && <div className="fixed inset-0 z-20" onMouseDown={() => setTypeOpen(false)} />}
            {tierFilter === "update" ? (
              /* ===== SEGMENT UPDATE (F10a) — info terbaru project garapan ===== */
              <div className="enter space-y-3">
                {!updates?.length ? (
                  <p className="mt-10 text-center text-xs text-dim">Nol update. Cron cek 2x/hari — project garapan dengan pesan baru di grup bakal muncul di sini.</p>
                ) : updates.map((u: UpdGroup, gi: number) => (
                  <section key={u.project_id} className="enter rounded-xl border border-line bg-panel p-4" style={{ animationDelay: `${Math.min(gi, 8) * 60}ms` }}>
                    <div className="flex items-baseline justify-between gap-2">
                      <h3 className="text-[14px] font-semibold">{u.name}{u.opp_id ? <a href={`/project?id=${u.opp_id}`} className="ml-1 text-[10px] text-link">garapan ↗</a> : null}</h3>
                      {u.tier ? <span className={`font-mono text-[11px] font-bold uppercase tracking-wider ${TIER_STYLE[u.tier]?.label ?? ""}`}>{u.tier}</span> : null}
                    </div>
                    <ul className="mt-2 space-y-2">
                      {u.updates.map((it: UpdateRec, j: number) => (
                        <li key={j} className="rounded-lg bg-panel2 p-2.5 text-xs">
                          <p>{it.ringkasan}</p>
                          {it.hint ? <p className="mt-1 text-[11px] text-signal">💡 {it.hint}</p> : null}
                          <p className="mt-1 font-mono text-[10px] text-dim">{it.n_pesan} pesan · {timeAgo(String(it.at))}</p>
                          {it.sample?.length ? (
                            <details className="mt-1">
                              <summary className="cursor-pointer text-[10px] text-link">sumber ({it.sample.length})</summary>
                              <ul className="mt-1 space-y-1">
                                {it.sample.map((sm: { chat: string; date: string; text: string }, k: number) => (
                                  <li key={k} className="text-[10px] text-dim">
                                    <a href={`https://t.me/${sm.chat}/${""}`} className="tap text-link" onClick={(ev) => ev.preventDefault()}>{sm.chat}</a> · {String(sm.date).slice(0, 10)} — {sm.text.slice(0, 120)}
                                  </li>
                                ))}
                              </ul>
                            </details>
                          ) : null}
                        </li>
                      ))}
                    </ul>
                  </section>
                ))}
              </div>
            ) : (
            <div className="md:grid md:grid-cols-2 md:items-start md:gap-3">
            {visibleOpps.map((o, i) => {
              const links: string[] = (() => { try { return JSON.parse(o.links_json ?? "[]"); } catch { return []; } })();
              const ts = TIER_STYLE[o.tier] ?? TIER_STYLE.C;
              return (
                <article key={o.id} className={`${leaving.includes(o.id) ? "card-out" : "enter"} mb-3 rounded-xl border border-line border-l-[3px] bg-panel p-4 md:mb-0 ${ts.spine}`}
                  style={{ animationDelay: `${Math.min(i, 8) * 60}ms` }}>
                  <div className="flex items-baseline justify-between gap-2">
                    <h2 className="text-[15px] font-semibold leading-snug">
                      <a href={`/opportunity?id=${o.id}`} className="hover:text-link">
                        <span className="mr-1" style={{ color: rarity(o).color }} title={rarity(o).label}>{rarity(o).sym}</span>
                        {o.name} <span className="text-[10px] font-normal text-dim">detail ↗</span>
                      </a>
                    </h2>
                    <span className={`font-mono text-[11px] font-bold uppercase tracking-wider ${ts.label}`}>{o.tier}</span>
                  </div>
                  <p className="mt-1 font-mono text-[11px] text-dim">
                    {o.quest_type} · {o.chat} · {timeAgo(o.created_at)}
                  </p>
                  {/* verdict hat-probe (F7a) — hasil cek otomatis harus TERLIHAT.
                      Dulu verdict ditulis ke settings dan tak pernah dibaca UI,
                      jadi kartu duduk di antrean seolah belum pernah dicek. */}
                  {(() => {
                    const pv = probeOf(o);
                    if (!pv) return null;
                    const tip = [
                      o.probe_title ? `judul: ${o.probe_title}` : "",
                      o.probe_url ? `url: ${o.probe_url}` : "",
                      o.probe_fields != null ? `field isian: ${o.probe_fields}` : "",
                      o.probe_n ? `probe ke-${o.probe_n}` : "",
                      o.probed_at ? `dicek ${timeAgo(o.probed_at)}` : "",
                    ].filter(Boolean).join(" · ");
                    return (
                      <div className="mt-1.5">
                        <span className={`rounded border px-1.5 py-0.5 font-mono text-[10px] ${pv.cls}`} title={tip}>
                          {pv.icon} probe: {pv.label}
                        </span>
                      </div>
                    );
                  })()}
                  {/* enrichment F3 — data LLM dibayar, harus keliatan (port v1 C6) */}
                  {(() => {
                    const e = tryEnr(o.enrichment);
                    const fund = fundOf(o);
                    const tok = (e?.tokenomics ?? "").trim();
                    const xf = (e?.x_followers ?? "").trim();
                    if (!fund && !tok && !xf) return null;
                    return (
                      <div className="mt-1.5 flex flex-wrap gap-1.5">
                        {fund && <span className="rounded border border-tier-a/50 bg-tier-a/10 px-1.5 py-0.5 font-mono text-[10px] text-tier-a" title={`Klaim funding: ${fund}`}>💰 {fund.slice(0, 26)}{fund.length > 26 ? "…" : ""}</span>}
                        {tok && tok.toLowerCase() !== "unknown" && <span className="rounded border border-line bg-base px-1.5 py-0.5 font-mono text-[10px] text-dim" title={`Tokenomics: ${tok}`}>🪙 {tok.slice(0, 30)}{tok.length > 30 ? "…" : ""}</span>}
                        {xf && xf.toLowerCase() !== "unknown" && <span className="rounded border border-line bg-base px-1.5 py-0.5 font-mono text-[10px] text-dim">𝕏 {xf}</span>}
                        <a href={`https://x.com/search?q=${encodeURIComponent(`"${o.name}" funding raised`)}&f=live`} target="_blank" rel="noreferrer"
                          className="rounded border border-line bg-base px-1.5 py-0.5 font-mono text-[10px] text-link hover:border-signal/50">cek di X ↗</a>
                      </div>
                    );
                  })()}
                  {o.body && (
                    <p className={`mt-2 whitespace-pre-wrap text-[13px] leading-relaxed text-ink/80 ${expanded === o.id ? "expand-in" : "line-clamp-3"}`}>
                      {expanded === o.id
                        ? renderBodyWithLinks(o.body)
                        : (o.body.replace(/https?:\/\/\S+/g, "").trim().slice(0, 240) || o.body.trim().slice(0, 240))}
                    </p>
                  )}
                  {/* Toggle "instruksi lengkap" + link "buka halaman" dulu dua elemen inline
                      bersebelahan tanpa jarak -> terbaca "lengkapbuka". Sekarang satu baris
                      flex: toggle kiri, link kanan (ml-auto), jeda 16px, dan link turun ke
                      baris sendiri kalau layar sempit (flex-wrap). */}
                  {(() => {
                    // Link SELALU di slot kanan (ml-auto) — satu kolom dengan `hapus` di baris
                    // aksi di bawahnya, jadi mata belajar satu posisi. Toggle dibuat abu
                    // (text-dim): dulu hijau juga, bersaing dengan link + Garap + cek di X.
                    const hasToggle = !!(o.body && o.body.trim().length > 240);
                    if (!hasToggle && !links[0]) return null;
                    return (
                      <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1.5">
                        {hasToggle && (
                          <button onClick={() => setExpanded(expanded === o.id ? null : o.id)}
                            className="tap text-[11px] text-dim hover:text-ink">
                            {expanded === o.id ? "▲ tutup" : "▼ instruksi lengkap"}
                          </button>
                        )}
                        {links[0] && (
                          <a href={links[0]} target="_blank" rel="noreferrer"
                            className="tap ml-auto inline-flex items-center gap-1 text-[12px] text-link underline decoration-link/40 underline-offset-4">
                            buka halaman ↗
                          </a>
                        )}
                      </div>
                    );
                  })()}
                  <div className="mt-3 flex gap-2">
                    {oppView === "acc" ? (
                      <>
                        <button onClick={async () => { if (await post("/api/opportunities", { id: o.id, action: "unacc" })) { say("↩︎ batal — kartu balik ke Peluang"); load(); } }}
                          className="rounded-lg border border-alert/60 px-4 py-2 min-h-9 text-xs font-semibold text-alert active:scale-95">Batalkan</button>
                        <span className="self-center text-[11px] text-dim">nunggu executor</span>
                      </>
                    ) : oppView === "garap" ? (
                      <>
                        <button onClick={() => setDialog({ opp: o, mode: "done" })}
                          className="rounded-lg bg-moss px-4 py-2 min-h-9 text-xs font-semibold text-base active:scale-95">✅ Tutup + outcome</button>
                        <span className="self-center text-[11px] text-dim">sudah jadi garapan</span>
                      </>
                    ) : (
                      <>
                        <button onClick={() => setDialog({ opp: o, mode: "garap" })}
                          className="rounded-lg bg-signal px-4 py-2 min-h-9 text-xs font-semibold text-base active:scale-95">Garap</button>
                        <button onClick={async () => { if (await post("/api/opportunities", { id: o.id, action: "acc" })) { say("🧪 masuk gerbang Validasi — cek di tab Agent"); load(); } }}
                          className="rounded-lg border border-signal/60 px-3 py-2 min-h-9 text-xs text-signal active:scale-95">🚀 Auto</button>
                        <button onClick={() => setDialog({ opp: o, mode: "skip" })}
                          className="rounded-lg border border-line px-4 py-2 min-h-9 text-xs text-dim active:scale-95">Skip</button>
                        <button onClick={() => setConfirmDelCard(o)} className="ml-auto flex h-9 min-w-11 items-center justify-center rounded-lg px-2 text-[11px] text-alert hover:bg-alert/10">hapus</button>
                      </>
                    )}
                  </div>
                </article>
              );
            })}
            </div>
            )}
          </>
        )}
      </main>

      {/* bottom nav — port v1: fixed bawah, icon + label, safe-area iPhone */}
      <nav
        className="fixed inset-x-0 bottom-0 z-30 border-t border-line bg-base/95 backdrop-blur md:hidden"
        style={{ paddingBottom: "env(safe-area-inset-bottom)" }}
        aria-label="Navigasi utama"
      >
        <div className="relative mx-auto grid max-w-xl grid-cols-4">
          {/* F: indikator geser — dulu cuma warna teks yang berubah, mata operator
              harus mencari sendiri tab mana yang aktif. */}
          <span className="nav-pill" aria-hidden
            style={{ transform: `translateX(${Math.max(0, TABS.indexOf(tab)) * 100}%)` }} />
          {TABS.map((t) => (
            <button key={t} onClick={() => setTab(t)} aria-current={tab === t ? "page" : undefined}
              className={`flex min-h-14 w-full flex-col items-center justify-center gap-1 transition-colors ${
                tab === t ? "text-signal" : "text-dim"
              }`}>
              {ICONS[t]()}
              <span className="text-[10px]">{TAB_LABEL[t]}</span>
            </button>
          ))}
        </div>
      </nav>

      {/* dialog garap/outcome */}
      {dialog && (
        <div className="fixed inset-0 z-30 flex items-end justify-center bg-black/60 sm:items-center" onClick={() => setDialog(null)}>
          <div className="dialog-in w-full max-w-md rounded-t-2xl border border-line bg-panel2 p-5 sm:rounded-2xl" onClick={(e) => e.stopPropagation()}>
            <h3 className="text-sm font-semibold">
              {dialog.mode === "garap" ? `Garap ${dialog.opp.name}?` : dialog.mode === "done" ? `Outcome — ${dialog.opp.name}` : `Alasan skip — ${dialog.opp.name}`}
            </h3>
            {dialog.mode === "garap" ? (
              <p className="mt-2 text-[13px] text-dim">Project baru dibuat di Garapan (checklist manual). Kartu pindah dari Peluang.</p>
            ) : (
              <>
                {dialog.mode === "done" && (
                  <input value={reward} onChange={(e) => setReward(e.target.value)} placeholder="Reward (opsional) — mis. 50 XP, WL"
                    className="mt-3 w-full rounded-lg border border-line bg-panel px-3 py-2 text-sm outline-none focus:border-signal/60" />
                )}
                <textarea value={text} onChange={(e) => setText(e.target.value)} rows={3}
                  placeholder={dialog.mode === "done" ? "Hasil garapan (wajib)…" : "Kenapa di-skip (wajib)…"}
                  className="mt-3 w-full resize-none rounded-lg border border-line bg-panel px-3 py-2 text-sm outline-none focus:border-signal/60" />
                {dialog.mode === "skip" && (
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {["bukan garapan serius", "butuh dana", "deadline kelewat", "sudah pernah"].map((chip) => (
                      <button key={chip} onClick={() => setText(chip)} className="rounded-full border border-line px-2.5 py-1 text-[11px] text-dim active:scale-95">{chip}</button>
                    ))}
                  </div>
                )}
              </>
            )}
            <div className="mt-4 flex gap-2">
              <button onClick={() => setDialog(null)} className="flex-1 rounded-lg border border-line py-2 text-sm text-dim active:scale-95">Batal</button>
              <button onClick={submitDialog} className="flex-1 rounded-lg bg-signal py-2 text-sm font-semibold text-base active:scale-95">
                {dialog.mode === "garap" ? "Ya, garap" : "Simpan"}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* dialog hapus project */}
      {confirmDel && (
        <div className="fixed inset-0 z-30 flex items-center justify-center bg-black/70 backdrop-blur-[2px]" onClick={() => setConfirmDel(null)}>
          <div className="dialog-in w-full max-w-xs rounded-2xl border border-line bg-panel2 p-5 text-center" onClick={(e) => e.stopPropagation()}>
            <p className="text-sm">Hapus <b>{confirmDel.name}</b> beserta task-nya? Permanen.</p>
            <div className="mt-4 flex gap-2">
              <button onClick={() => setConfirmDel(null)} className="flex-1 rounded-lg border border-line py-2 text-sm text-dim">Batal</button>
              <button onClick={async () => { if (await post("/api/projects", { id: confirmDel.id, action: "delete" })) { say("🗑 terhapus"); setConfirmDel(null); load(); } }}
                className="flex-1 rounded-lg bg-alert py-2 text-sm font-semibold text-base">Hapus</button>
            </div>
          </div>
        </div>
      )}

      {/* dialog hapus kartu peluang */}
      {confirmDelCard && (
        <div className="fixed inset-0 z-30 flex items-center justify-center bg-black/70 backdrop-blur-[2px]" onClick={() => setConfirmDelCard(null)}>
          <div className="dialog-in w-full max-w-xs rounded-2xl border border-line bg-panel2 p-5 text-center" onClick={(e) => e.stopPropagation()}>
            <p className="text-sm">Hapus kartu <b>{confirmDelCard.name}</b> permanen?</p>
            <div className="mt-4 flex gap-2">
              <button onClick={() => setConfirmDelCard(null)} className="flex-1 rounded-lg border border-line py-2 text-sm text-dim">Batal</button>
              <button onClick={async () => { if (await fetch(`/api/opportunities/${confirmDelCard.id}`, { method: "DELETE" }).then((x) => x.json())) { say("🗑 kartu kehapus"); const id = confirmDelCard.id; setConfirmDelCard(null); leaveThen(id, load); } }}
                className="flex-1 rounded-lg bg-alert py-2 text-sm font-semibold text-base">Hapus</button>
            </div>
          </div>
        </div>
      )}

      {/* dialog batalkan garapan */}
      {confirmUnGarap && (
        <div className="fixed inset-0 z-30 flex items-center justify-center bg-black/70 backdrop-blur-[2px]" onClick={() => setConfirmUnGarap(null)}>
          <div className="dialog-in w-full max-w-xs rounded-2xl border border-alert/50 bg-panel2 p-5 text-center" onClick={(e) => e.stopPropagation()}>
            <p className="text-sm">Batalkan garapan <b>{confirmUnGarap.name}</b>?</p>
            <p className="mt-2 text-[11px] leading-relaxed text-alert/90">
              Project + semua tugas + folder workspace di ./workspace/<b>terhapus total</b>. Kartu balik ke Peluang. Tidak bisa dibalikin.
            </p>
            <div className="mt-4 flex gap-2">
              <button onClick={() => setConfirmUnGarap(null)} className="flex-1 rounded-lg border border-line py-2 text-sm text-dim">Batal</button>
              <button onClick={async () => {
                if (await post("/api/projects", { id: confirmUnGarap.id, action: "unGarap" })) {
                  say("↩️ kartu balik ke Peluang, jejak project terhapus");
                  setConfirmUnGarap(null); load();
                }
              }} className="flex-1 rounded-lg bg-alert py-2 text-sm font-semibold text-base">Ya, batalkan</button>
            </div>
          </div>
        </div>
      )}

      {/* toast */}
      {toast && (
        <div className="fixed bottom-24 left-1/2 z-40 -translate-x-1/2">
          <div className={`${toastOut ? "toast-out" : "dialog-in"} rounded-full border border-line bg-panel2 px-4 py-2 text-xs text-ink shadow-lg`}>{toast}</div>
        </div>
      )}
    </div>
  );
}

/* ── MODE AA (Setelan, fitur #11 / A8-A9) ──────────────────────────────
 * Satu sumber kebenaran mode_state = /api/aa/mode (sama dengan tab Agent).
 * Dua aksi nyalakan mode dari Setelan WAJIB lewat modal ringkasan setup
 * (A8): standby→auto / standby→semi menampilkan setup yang akan dipakai,
 * "Batal" = tidak ada perubahan. Status live AA poll 8s (A9). */
function ModeAaPanel({ say }: { say: (m: string) => void }) {
  const [mode, setMode] = useState<"off" | "standby" | "semi" | "auto">("standby");
  const [aa, setAa] = useState<any>(null);
  const [setup, setSetup] = useState<any>(null);
  const [driver, setDriver] = useState("gate_scanner");
  const [autoApprove, setAutoApprove] = useState(true);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [confirmMode, setConfirmMode] = useState<"semi" | "auto">("auto");
  const [tickBusy, setTickBusy] = useState(false);

  const load = () => {
    Promise.all([
      fetch("/api/aa/mode").then((r) => r.json()).catch(() => null),
      fetch("/api/aa/status").then((r) => r.json()).catch(() => null),
      fetch("/api/aa/autoapprove").then((r) => r.json()).catch(() => null),
      fetch("/api/aa/driver").then((r) => r.json()).catch(() => null),
      fetch("/api/aa/autopilot").then((r) => r.json()).catch(() => null),
    ]).then(([m, s, a, d, ap]) => {
      if (m?.mode) setMode(m.mode);
      if (s?.ok) setAa(s);
      if (a?.ok) setAutoApprove(a.auto_autoapprove);
      if (d?.ok) setDriver(d.driver);
      if (ap?.parsed) setSetup(ap.parsed);
    });
  };
  useEffect(() => {
    load();
    const t = setInterval(load, 8000);
    return () => clearInterval(t);
  }, []);

  const setModePost = async (next: "off" | "standby" | "semi" | "auto") => {
    const r = await fetch("/api/aa/mode", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ mode: next }) });
    const j = await r.json();
    if (j.ok === false) say(`⚠️ ${j.error ?? "gagal"}`);
    else { setMode(j.mode); say(`Mode → ${j.mode}`); }
    load();
  };

  const choose = (next: "semi" | "auto") => {
    if (mode === "standby") { setConfirmMode(next); setConfirmOpen(true); return; }
    setModePost(next === "auto" ? "standby" : "standby"); // toggle off dari mode aktif
  };

  const banner = mode === "auto" ? "⚡ Auto aktif — Semi terkunci"
    : mode === "semi" ? "~ Semi aktif — Auto terkunci"
    : mode === "off" ? "⏸ OFF" : "🌿 Standby";

  return (
    <section className="rounded-xl border border-line bg-panel p-4">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-sm font-semibold">Mode AA</h2>
          <p className="text-[11px] text-dim">Kontrol Semi / Auto pilot — satu sumber dengan tab Agent. Status live aa di bawah.</p>
        </div>
        <span className={`rounded-full px-2.5 py-1 text-[10px] font-bold ${mode === "auto" ? "bg-signal/15 text-signal" : mode === "semi" ? "bg-moss/15 text-moss" : "bg-panel2 text-dim"}`}>{banner}</span>
      </div>

      {/* status live AA */}
      <div className="mt-3 grid grid-cols-2 gap-2 text-xs">
        {[
          ["Mode aa", aa?.aa_mode ?? "…"],
          ["Identity", aa?.identity ?? "…"],
          ["Wallet", `${aa?.wallet_label ?? "…"} (${aa?.wallets ?? "?"})`],
          ["Gates", String(aa?.gates_pending ?? 0)],
          ["Zone", `${aa?.kill ? "KILL" : "normal"}`],
          ["Last tick", aa?.ts ? timeAgo(aa.ts) : "…"],
        ].map(([k, v]) => (
          <div key={String(k)} className="rounded-lg bg-panel2 px-3 py-2">
            <div className="text-[10px] text-dim">{k}</div>
            <div className="font-semibold">{v}</div>
          </div>
        ))}
      </div>

      {/* toggle + driver + parkir */}
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <button onClick={() => choose("semi")} disabled={mode === "semi"}
          className="rounded-lg border border-line bg-base px-3 py-2 text-xs active:scale-95 disabled:opacity-40">
          ~ Semi Auto {mode === "semi" && "✓"}
        </button>
        <button onClick={() => choose("auto")} disabled={mode === "auto"}
          className="rounded-lg border border-line bg-base px-3 py-2 text-xs active:scale-95 disabled:opacity-40">
          🤖 Auto Pilot {mode === "auto" && "✓"}
        </button>
        {mode !== "standby" && mode !== "off" && (
          <button onClick={() => setModePost("standby")} className="rounded-lg border border-alert/50 bg-alert/10 px-3 py-2 text-xs text-alert active:scale-95">
            ⏹ Matikan → Standby
          </button>
        )}
        <button onClick={async () => { setTickBusy(true); const r = await fetch("/api/aa/tick", { method: "POST" }).catch(() => null); setTickBusy(false); const j = await r?.json().catch(() => null); say((j && j.ok === false) ? `⚠️ ${j.error}` : "✅ tick selesai"); }} disabled={tickBusy || mode !== "auto"}
          className="rounded-lg border border-line bg-base px-3 py-2 text-xs active:scale-95 disabled:opacity-40">
          {tickBusy ? "⏳…" : "▶ tick"}
        </button>
      </div>

      <div className="mt-3 flex flex-wrap items-center justify-between gap-2 text-[11px] text-dim">
        <label className="flex items-center gap-1.5">
          Driver
          <select value={driver} onChange={async (e) => { const v = e.target.value; const r = await fetch("/api/aa/driver", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ driver: v }) }).then((x) => x.json()); if (r.ok) setDriver(v); }}
            className="rounded-lg border border-line bg-base px-2 py-1.5 text-[11px]">
            <option value="gate_scanner">📥 Gate scanner</option>
            <option value="radar">📡 Radar scan</option>
          </select>
        </label>
        <label className="flex items-center gap-1.5">
          Parkir-ACC
          <button onClick={async () => { const r = await fetch("/api/aa/autoapprove", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ value: !autoApprove }) }).then((x) => x.json()); if (r.ok) setAutoApprove(r.auto_autoapprove); }}
            className={`relative h-5 w-9 rounded-full transition ${autoApprove ? "bg-moss" : "bg-panel2"}`}>
            <span className={`absolute top-0.5 h-4 w-4 rounded-full bg-white transition-all ${autoApprove ? "left-[18px]" : "left-0.5"}`} />
          </button>
        </label>
      </div>

      {/* Modal konfirmasi A8 — ringkasan setup sebelum mode aktif */}
      {confirmOpen && (
        <div className="fixed inset-0 z-50 flex items-end justify-center bg-black/60 p-4">
          <div className="w-full max-w-sm rounded-2xl border border-line bg-panel p-4">
            <h3 className="mb-1 text-base font-semibold">Aktifkan {confirmMode === "auto" ? "Auto Pilot" : "Semi Auto"}?</h3>
            <p className="mb-3 text-xs text-dim">Ringkasan setup yang akan dipakai (A8):</p>
            <div className="mb-3 space-y-1 rounded-lg bg-panel2 p-3 text-xs">
              {[
                ["Driver", driver === "gate_scanner" ? "Gate scanner" : "Radar scan"],
                ["Autopilot aa", setup?.enabled ? "ON" : "OFF"],
                ["max_quests_per_run", String(setup?.max_quests_per_run ?? 1)],
                ["Kuota quest/hari", String(setup?.limit_per_day?.quests ?? 25)],
                ["Interval", `${setup?.intervals?.quests_min ?? 8} mnt`],
                ["Parkir-ACC", autoApprove ? "ON" : "OFF"],
                ["Identity", aa?.identity ?? "executor1"],
                ["Mode aa", aa?.aa_mode ?? "balanced"],
                ["Active hours", Array.isArray(setup?.active_hours) ? setup.active_hours.join("–") : "7–24"],
              ].map(([k, v]) => (
                <div key={String(k)} className="flex items-center justify-between">
                  <span className="text-dim">{k}</span>
                  <span className="font-medium">{v}</span>
                </div>
              ))}
            </div>
            <div className="flex gap-2">
              <button onClick={() => setConfirmOpen(false)} className="flex-1 rounded-lg bg-panel2 px-3 py-2 text-sm active:scale-95">Batal</button>
              <button onClick={async () => { setConfirmOpen(false); await setModePost(confirmMode); }} className="flex-1 rounded-lg bg-moss/20 px-3 py-2 text-sm font-semibold text-moss active:scale-95">✔ Terapkan & aktifkan</button>
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
