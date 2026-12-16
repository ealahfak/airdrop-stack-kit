#!/usr/bin/env node
/**
 * Gate regresi screener peluang — V1 vs V2 pada korpus arsip yang SAMA.
 *
 * Kenapa ada: port V1→V2 diklaim "PORT V1" di banyak tempat, tapi klaim itu
 * tidak pernah diukur. Gate ini mengukur 3 hal yang bisa memburuk tanpa error:
 *
 *   A. COVERAGE  — peluang yang V2 buang tapi V1 tangkap (kehilangan diam-diam)
 *   B. QUEST_TYPE — kartu yang jenis garapannya beda dari V1 (salah kategori)
 *   C. NAME      — kartu yang namanya ticker token / bukan identitas proyek
 *
 * Ambang: A harus 0 (V2 tidak boleh lebih buruk dari V1 dalam menangkap),
 * B harus <= 5% kartu, C harus 0 untuk ticker yang muncul sebagai $TICKER.
 *
 * Pakai:  npx tsx scripts/gate-screen-regression.ts [--json]
 * Exit:   0 = lolos, 1 = ada regresi
 */
import db from "../src/lib/db";
import {
  screenMessage,
  guessQuestType as v2QuestType,
  type BuzzInput,
} from "../src/lib/screen";

/* ── salinan PERSIS screener peluang V1 (airdrop-tracker/src/lib/news.ts) ──
   Disalin, bukan diimpor: V1 punya dependensi db/llm yang tidak boleh
   dijalankan di proses V2. Setiap perubahan di sini harus dicocokkan ulang
   dengan sumber V1. */
const V1_OPPO =
  /airdrop|testnet|quest|galxe|zealy|layer3|points?|faucet|farming|incentive|campaign|early ?access|whitelist|waitlist|mainnet|tge|presale|interaction|task|agentic|mint|\.ai\b/i;
const V1_NAME_DENY = new Set([
  "NEW","LIVE","TESTNET","MAINNET","DEVNET","AIRDROP","QUEST","SEASON","REWARD","REWARDS",
  "FAUCET","WHITELIST","WAITLIST","UPDATE","ALERT","INFO","GUIDE","TASK","TASKS","EVM","NFT",
  "WL","TGE","AMA","CLAIM","POINTS","CAMPAIGN","MINI","APP","WEB","DAPP","SEPOLIA","HOLESKY",
  "GOERLI","AMOY","ALWAYS","NEVER","USE","WALLET","HOLD","BUY","JOIN","STAKE","BRIDGE","SOURCE",
  "NOTE","STEP","TOTAL","SUPPLY","MAX","MIN","ETH","BNB","SOL","USDT","USDC","BTC","API","RPC",
]);

function v1FirstUrl(t: string): string {
  return t.match(/https?:\/\/[^\s<>"')\]]+/)?.[0]?.replace(/[.,)]+$/, "") ?? "";
}
function v1IsInfra(u: string): boolean {
  let h = "";
  try {
    h = new URL(u).hostname.toLowerCase();
  } catch {
    return true;
  }
  if (/(^|[.\-])(bridge|faucet|explorer|scan|rpc|docs?|dispensary)([.\-]|$)/.test(h)) return true;
  const root = h.split(".").slice(-2, -1)[0] ?? "";
  return /^(x|twitter|t|telegram|discord|github|medium|mirror|youtu|youtube|opensea|galxe|zealy|layer3|questn|linktr|notion|gitbook|reddit|instagram)$/.test(
    root,
  );
}
function v1ProjectNameFromText(text: string): string {
  const head = (text ?? "").replace(/\s+/g, " ").slice(0, 200);
  const re = /\b([A-Z][A-Z0-9]{2,15})\b/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(head))) {
    const tok = m[1];
    if (V1_NAME_DENY.has(tok)) continue;
    if (/^\d+$/.test(tok)) continue;
    const after = head.slice(m.index + tok.length, m.index + tok.length + 40).toLowerCase();
    if (/testnet|mainnet|devnet|airdrop|season|quest|point|campaign|launch|live|whitelist|waitlist|presale|tge/.test(after)) {
      return tok;
    }
  }
  return "";
}
function v1Heuristic(text: string): { name: string; link: string } | null {
  if (!V1_OPPO.test(text)) return null;
  const first = v1FirstUrl(text);
  if (!first || /t\.me\/|telegram\.me\/|x\.com\/|twitter\.com\/|youtu/i.test(first)) return null;
  const links = [first, ...text.split(/\s+/).filter((t) => /^https?:\/\//i.test(t))];
  const link = links.find((u) => u && !v1IsInfra(u)) ?? first;
  let name = v1ProjectNameFromText(text);
  if (!name) {
    try {
      const host = new URL(link).hostname.replace(/^www\.|^app\.|^portal\.|^testnet\.|^earn\./i, "");
      const root = (host.split(".").slice(-2, -1)[0] ?? "").toLowerCase();
      if (root.length >= 3 && /[a-z]/.test(root) && !/^[0-9a-f]{12,}$/.test(root)) {
        name = root.replace(/[-_]+/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
      }
    } catch {
      /* link rusak */
    }
  }
  if (!name) {
    const km = text.match(
      /\b([A-Z][A-Za-z0-9]{2,20}(?:\s+[A-Z][A-Za-z0-9]{2,20})?)\s+(?:airdrop|testnet|mainnet|quest|WL\b|whitelist|waitlist|campaign|points?|incentiv)/,
    );
    if (km) name = km[1];
  }
  if (!name) return null;
  return { name: name.slice(0, 80), link };
}
function v1QuestType(text: string): string {
  const t = text.toLowerCase();
  if (/\bnode|\bvalidator\b/.test(t)) return "node";
  if (/testnet|devnet/.test(t)) return "testnet";
  if (/mainnet/.test(t)) return "mainnet";
  if (/\bnft\b|freemint|\bwl\b|whitelist|\bmint\b|opensea|collection|reveal/.test(t)) return "nft";
  if (/galxe|zealy|layer3|crew3|questn|\bquest\b|\bmission\b|weekly task|season \d|week \d/.test(t)) return "quest";
  if (/waitlist|\bform\b|registrasi|\bdaftar\b|\bregister\b|sign.?up/.test(t)) return "waitlist";
  if (/telegram (mining )?bot|\bminer\b|tap.?to.?earn/.test(t)) return "bot";
  if (/follow|retweet|\brt\b|socials|\bkyc\b|connect.{0,20}(account|x\b|telegram|tg\b)|\blike\b|\bcomment\b/.test(t)) return "social";
  return "other";
}

/* ── kasus only-V1 yang SUDAH DITINJAU dan memang harus ditolak V2 ──────
 * V1 menerima nama tool/platform sebagai "proyek" — itu bug V1, bukan
 * keunggulan. Didaftarkan eksplisit supaya penolakan ini jadi KEPUTUSAN
 * tercatat, bukan kebetulan: kalau muncul only-V1 baru di luar daftar ini,
 * gate gagal dan harus ditinjau manusia. */
const REVIEWED_V1_FALSE_POSITIVE: Array<{ name: string; why: string }> = [
  { name: "Sol Incinerator", why: "tool pemeriksa airdrop, bukan proyek" },
  { name: "Taskonx", why: "platform quest, nama proyek ada di path" },
  { name: "Forms", why: "link Google Forms, bukan identitas proyek" },
  // V1 menamai kartu dari PLATFORM quest-nya. "Zealy x MEXC Prize Pool" →
  // proyeknya MEXC, Zealy cuma tempat questboard-nya (zealy.io/cw/mexc/...).
  // Sama kelasnya dengan Taskonx/Galxe — GENERIC_WORDS sudah memuatnya.
  { name: "Zealy", why: "platform quest (zealy.io/cw/mexc), proyeknya MEXC" },
];

/* ── jalankan ─────────────────────────────────────────────────────────── */
const LIMIT = Number(process.env.GATE_LIMIT ?? 400);
const rows = db
  .prepare("SELECT text FROM messages ORDER BY date DESC LIMIT ?")
  .all(LIMIT) as { text: string }[];
const archive = db
  .prepare("SELECT text, chat, reactions, replies FROM messages WHERE datetime(date) > datetime('now','-7 days')")
  .all() as BuzzInput[];

const onlyV1: string[] = [];
const questDiff: Record<string, number> = {};
const questExamples: string[] = [];
const questFixExamples: string[] = [];
const questShiftExamples: string[] = [];
let questBad = 0, questFix = 0, questShift = 0;
const tickerCards: string[] = [];
let cards = 0;
let both = 0;

for (const r of rows) {
  const a = v1Heuristic(r.text);
  const b = screenMessage(r.text, archive);
  if (a && b) both++;
  if (a && !b) onlyV1.push(`${a.name} ← ${r.text.replace(/\s+/g, " ").slice(0, 90)}`);
  if (!b) continue;
  cards++;

  // B. quest_type — dinilai ARAH, bukan cuma dihitung.
  //    Gate versi lama menghitung SETIAP divergensi dari V1 sebagai "salah".
  //    Itu jadi salah arah begitu V2 sengaja membaik: terukur 9/170 "salah"
  //    padahal 0 regresi — 21 perbaikan (V1 `other` → V2 spesifik) dan 12
  //    geser antar-tipe spesifik. Yang benar-benar merugikan cuma satu arah:
  //    V2 jatuh ke `other` padahal V1 punya tipe spesifik (kartu kehilangan
  //    kategori → tidak muncul di filter). Itu yang dihitung sebagai salah.
  const qa = v1QuestType(r.text);
  const qb = b.quest_type;
  if (qa !== qb) {
    const k = `${qa} → ${qb}`;
    questDiff[k] = (questDiff[k] ?? 0) + 1;
    if (qb === "other") {
      questBad++;
      if (questExamples.length < 6) questExamples.push(`REGRESI ${k} | ${r.text.replace(/\s+/g, " ").slice(0, 80)}`);
    } else if (qa === "other") {
      questFix++;
      if (questFixExamples.length < 6) questFixExamples.push(`PERBAIKAN ${k} | ${r.text.replace(/\s+/g, " ").slice(0, 80)}`);
    } else {
      questShift++;
      if (questShiftExamples.length < 6) questShiftExamples.push(`GESER ${k} | ${r.text.replace(/\s+/g, " ").slice(0, 80)}`);
    }
  }

  // C. nama = ticker token yang muncul sebagai $TICKER di teks.
  //    Bukan otomatis salah: "Vantis Network Airdrop ... $VANT" memang proyek
  //    Vantis. Yang salah = nama diambil dari ticker milik proyek LAIN, jadi
  //    kita cek apakah nama itu juga muncul di teks TANPA awalan dolar.
  const tickers = new Set([...r.text.matchAll(/\$([A-Z]{2,10})\b/g)].map((m) => m[1]));
  if (tickers.has(b.name)) {
    const bare = new RegExp(`(^|[^$\\w])${b.name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\b`, "i");
    const isOwnName = bare.test(r.text);
    if (!isOwnName) tickerCards.push(`${b.name} ← ${r.text.replace(/\s+/g, " ").slice(0, 80)}`);
  }
}

const questPct = cards ? (questBad / cards) * 100 : 0;

// only-V1 yang belum ditinjau = regresi nyata; sisanya penolakan sah.
const reviewedNames = new Set(REVIEWED_V1_FALSE_POSITIVE.map((x) => x.name));
const unreviewed = onlyV1.filter((line) => {
  const nm = line.split(" ← ")[0].trim();
  return !reviewedNames.has(nm);
});

const report = {
  corpus: rows.length,
  cards,
  both,
  onlyV1: onlyV1.length,
  onlyV1Unreviewed: unreviewed.length,
  onlyV1Examples: unreviewed.slice(0, 8),
  reviewedRejections: REVIEWED_V1_FALSE_POSITIVE,
  questBad,
  questPct: Number(questPct.toFixed(1)),
  questFix,
  questShift,
  questDiff,
  questExamples,
  questFixExamples,
  questShiftExamples,
  tickerCards: tickerCards.length,
  tickerExamples: tickerCards.slice(0, 8),
};

if (process.argv.includes("--json")) {
  console.log(JSON.stringify(report, null, 2));
} else {
  console.log(`KORPUS ${report.corpus} pesan · kartu V2 ${report.cards}\n`);
  console.log(`A. COVERAGE   hanya-V1 belum ditinjau: ${report.onlyV1Unreviewed}   (ambang 0)`);
  console.log(`   ${report.onlyV1} total only-V1, ${report.reviewedRejections.length} nama sudah ditinjau = penolakan sah:`);
  for (const x of report.reviewedRejections) console.log(`     - ${x.name}: ${x.why}`);
  for (const e of report.onlyV1Examples) console.log(`     REGRESI ${e}`);
  console.log(`\nB. QUEST_TYPE regresi: ${report.questBad} / ${report.cards} = ${report.questPct}%   (ambang 5%)`);
  console.log(`   perbaikan (V1 other → V2 spesifik): ${report.questFix}   geser antar-tipe spesifik: ${report.questShift}`);
  for (const [k, c] of Object.entries(report.questDiff).sort((x, y) => y[1] - x[1]).slice(0, 6)) {
    console.log(`     ${String(c).padStart(3)}x  ${k}`);
  }
  for (const e of report.questExamples) console.log(`     ${e}`);
  for (const e of report.questShiftExamples.slice(0, 4)) console.log(`     ${e}`);
  console.log(`\nC. NAMA=TICKER: ${report.tickerCards}   (ambang 0)`);
  for (const e of report.tickerExamples) console.log(`     ${e}`);
}

const fail: string[] = [];
if (report.onlyV1Unreviewed > 0) fail.push(`coverage: ${report.onlyV1Unreviewed} peluang hanya-V1 belum ditinjau`);
if (report.questPct > 5) fail.push(`quest_type: ${report.questPct}% regresi ke 'other' (ambang 5%)`);
if (report.tickerCards > 0) fail.push(`nama: ${report.tickerCards} kartu pakai ticker proyek lain`);

if (fail.length) {
  console.error(`\nGAGAL — ${fail.join("; ")}`);
  process.exit(1);
}
console.log(`\nLOLOS — tidak ada regresi terukur.`);
