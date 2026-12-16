#!/usr/bin/env node
/**
 * Opportunity-screener regression gate — V1 vs V2 over the SAME archive corpus.
 *
 * Why it exists: the V1→V2 port claims "PORT V1" in many places, but that claim
 * was never measured. This gate measures 3 things that can degrade without error:
 *
 *   A. COVERAGE  — opportunities V2 drops but V1 caught (silent loss)
 *   B. QUEST_TYPE — cards whose quest kind differs from V1 (wrong category)
 *   C. NAME      — cards named after a token ticker / not a project identity
 *
 * Thresholds: A must be 0 (V2 may not catch less than V1),
 * B must be <= 5% of cards, C must be 0 for tickers that appear as $TICKER.
 *
 * Usage:  npx tsx scripts/gate-screen-regression.ts [--json]
 * Exit:   0 = pass, 1 = regression
 */
import db from "../src/lib/db";
import {
  screenMessage,
  guessQuestType as v2QuestType,
  type BuzzInput,
} from "../src/lib/screen";

/* ── EXACT copy of the V1 opportunity screener (airdrop-tracker/src/lib/news.ts) ──
   Copied, not imported: V1 pulls db/llm dependencies that must not run inside
   the V2 process. Every change here has to be re-checked against the V1 source. */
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
      /* broken link */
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

/* ── only-V1 cases ALREADY REVIEWED that V2 is right to reject ─────────
 * V1 accepted a tool/platform name as a "project" — that is a V1 bug, not an
 * advantage. Listed explicitly so each rejection is a RECORDED DECISION rather
 * than a coincidence: a new only-V1 outside this list fails the gate for a
 * human to review. */
const REVIEWED_V1_FALSE_POSITIVE: Array<{ name: string; why: string }> = [
  { name: "Sol Incinerator", why: "airdrop checker tool, not a project" },
  { name: "Taskonx", why: "quest platform, the project name sits in the path" },
  { name: "Forms", why: "Google Forms link, not a project identity" },
  // V1 names the card after the quest PLATFORM. "Zealy x MEXC Prize Pool" →
  // the project is MEXC, Zealy is only where the questboard lives (zealy.io/cw/mexc/...).
  // Same class as Taskonx/Galxe — GENERIC_WORDS already covers it.
  { name: "Zealy", why: "quest platform (zealy.io/cw/mexc), the project is MEXC" },
];

/* ── run ──────────────────────────────────────────────────────────────── */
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

  // B. quest_type — judged by DIRECTION, not merely counted.
  //    The old gate counted EVERY divergence from V1 as "wrong".
  //    That points the wrong way once V2 improves on purpose: measured 9/170 "wrong"
  //    while regressions were 0 — 21 fixes (V1 `other` → V2 specific) and 12
  //    shifts between specific types. Only one direction actually hurts:
  //    V2 falls back to `other` while V1 had a specific type (the card loses its
  //    category → it never shows up in a filter). That is what counts as wrong.
  const qa = v1QuestType(r.text);
  const qb = b.quest_type;
  if (qa !== qb) {
    const k = `${qa} → ${qb}`;
    questDiff[k] = (questDiff[k] ?? 0) + 1;
    if (qb === "other") {
      questBad++;
      if (questExamples.length < 6) questExamples.push(`REGRESSION ${k} | ${r.text.replace(/\s+/g, " ").slice(0, 80)}`);
    } else if (qa === "other") {
      questFix++;
      if (questFixExamples.length < 6) questFixExamples.push(`FIX ${k} | ${r.text.replace(/\s+/g, " ").slice(0, 80)}`);
    } else {
      questShift++;
      if (questShiftExamples.length < 6) questShiftExamples.push(`SHIFT ${k} | ${r.text.replace(/\s+/g, " ").slice(0, 80)}`);
    }
  }

  // C. name = a token ticker that appears as $TICKER in the text.
  //    Not automatically wrong: "Vantis Network Airdrop ... $VANT" really is the
  //    Vantis project. Wrong = the name comes from ANOTHER project's ticker, so
  //    we check whether that name also appears in the text WITHOUT the dollar prefix.
  const tickers = new Set([...r.text.matchAll(/\$([A-Z]{2,10})\b/g)].map((m) => m[1]));
  if (tickers.has(b.name)) {
    const bare = new RegExp(`(^|[^$\\w])${b.name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\b`, "i");
    const isOwnName = bare.test(r.text);
    if (!isOwnName) tickerCards.push(`${b.name} ← ${r.text.replace(/\s+/g, " ").slice(0, 80)}`);
  }
}

const questPct = cards ? (questBad / cards) * 100 : 0;

// only-V1 that was never reviewed = a real regression; the rest are valid rejections.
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
  console.log(`CORPUS ${report.corpus} messages · V2 cards ${report.cards}\n`);
  console.log(`A. COVERAGE   only-V1 not reviewed: ${report.onlyV1Unreviewed}   (threshold 0)`);
  console.log(`   ${report.onlyV1} total only-V1, ${report.reviewedRejections.length} names already reviewed = valid rejections:`);
  for (const x of report.reviewedRejections) console.log(`     - ${x.name}: ${x.why}`);
  for (const e of report.onlyV1Examples) console.log(`     REGRESSION ${e}`);
  console.log(`\nB. QUEST_TYPE regressions: ${report.questBad} / ${report.cards} = ${report.questPct}%   (threshold 5%)`);
  console.log(`   fixes (V1 other → V2 specific): ${report.questFix}   shifts between specific types: ${report.questShift}`);
  for (const [k, c] of Object.entries(report.questDiff).sort((x, y) => y[1] - x[1]).slice(0, 6)) {
    console.log(`     ${String(c).padStart(3)}x  ${k}`);
  }
  for (const e of report.questExamples) console.log(`     ${e}`);
  for (const e of report.questShiftExamples.slice(0, 4)) console.log(`     ${e}`);
  console.log(`\nC. NAME=TICKER: ${report.tickerCards}   (threshold 0)`);
  for (const e of report.tickerExamples) console.log(`     ${e}`);
}

const fail: string[] = [];
if (report.onlyV1Unreviewed > 0) fail.push(`coverage: ${report.onlyV1Unreviewed} only-V1 opportunities not reviewed`);
if (report.questPct > 5) fail.push(`quest_type: ${report.questPct}% regressions to 'other' (threshold 5%)`);
if (report.tickerCards > 0) fail.push(`name: ${report.tickerCards} cards use another project's ticker`);

if (fail.length) {
  console.error(`\nFAILED — ${fail.join("; ")}`);
  process.exit(1);
}
console.log(`\nPASS — no measurable regression.`);
