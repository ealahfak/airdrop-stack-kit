// Heuristic screening — ported from v1 (commits e21fa0a/e38a7ed), zero LLM (K2).
// Reference source: the v1 tracker/src/lib/news.ts + types.ts

export const OPPO_GATE =
  /airdrop|new airdrops|airdrops|new testnet|testnet|quest|nft|bug ?hunt(?:ing|er)s?|points?|faucet|farming|incentive|campaign|early ?access|whitelist|waitlist|mainnet|tge|presale|interaction|task|agentic|mint|\.ai\b/i;

export const GENERIC_WORDS = new Set([
  "airdrop", "airdrops", "blockchain", "chain", "network", "protocol", "foundation", "finance",
  "official", "testnet", "mainnet", "quest", "labs", "lab", "dao", "the", "and",
  "app", "new", "token", "coin", "crypto", "quantum", "exchange", "model", "action",
  // airdrop-group jargon — if these count as buzz tokens the tier inflates ("Spherz GTD" -> S)
  "gtd", "wl", "fcfs", "nft", "mint", "season", "drop", "free", "claim", "reward",
  "rewards", "points", "task", "tasks", "waitlist", "whitelist", "presale", "tge",
  "og", "alpha", "spot", "allocation", "snapshot", "listing", "launch", "live",
  "farm", "farming", "eligible", "eligibility", "galxe", "zealy", "layer3", "campaign",
  "beta", "giveaway", "hold", "phase", "price", "round", "sale", "stake", "staking",
  // AUDIT F1 (30 Nov) — COMMON Indonesian/English words that slipped through as buzz tokens.
  // Measured: "kalian", "untuk", "masih", "belum", "bisa", "jangan", "lagi",
  // "semua" all reached tier A because these words appear in hundreds of
  // chat messages. Tier A triggers a notification, so this is not a cosmetic defect.
  "kalian", "untuk", "masih", "belum", "sudah", "bisa", "jangan", "lagi", "semua",
  // AUDIT F1b (30 Nov): Indonesian chat verbs/greetings that appear at the START
  // of a line and were then taken as the card name. Measured: "Garap ini Rame + Gratis" ->
  // card "Garap" tier A (notification!), "Gasiin ini bang" -> "Gasiin", "Modal $35 an
  // klo engk ada hradware" -> "Modal". 14 valid cards in the same run (ZENTRA,
  // Site 28, Rally, Ascenta, Vantis, SafePal, Ankou, Freemilk, RGBStone) were NOT
  // affected — these words never become project names.
  "garap", "gasiin", "gasin", "gas", "coba", "ikut", "buruan", "kejar", "modal",
  "rame", "ramai", "mantap", "gasken", "gaskeun", "otw", "udah", "udh", "aja", "saja",
  "bang", "mas", "bro", "kak", "min", "nih", "sih", "deh", "dong", "ya", "yah",
  "tambah", "level", "point", "buat", "cara", "gratis", "gampang", "mudah", "hasil",
  "main", "jalan", "punya", "mimin", "baru", "your", "instant", "trade",
  // AUDIT F1g (30 Nov): CHAIN names are not project names. Measured in the DB: card
  // #146 named "BASE" (content: "Finally akhirnya $BASE TGE 2666") and #170
  // "TON" (content: "TON FISH Airdrop"). Chains are mentioned in almost every
  // airdrop message, so these tokens create fake buzz too: "BASE" got tier A from
  // 14 messages that mention the chain, not the project. A project name is never
  // ONLY a chain name — a project on a chain uses its own name.
  // "sol"/"sui"/"sei" are deliberately NOT included: too short, often a
  // fragment of another word (sole/suitable), and not yet measured as a card.
  "base", "solana", "ethereum", "polygon", "arbitrum", "optimism", "avalanche",
  "tron", "monad", "berachain", "linea", "scroll", "zksync", "starknet",
  "hyperliquid", "plasma", "unichain", "bnb", "bsc", "ton",
  "pool", "market", "lancar", "checkpoint", "code", "kitty", "yang",
  "dengan", "dari", "pada", "akan", "ini", "itu", "juga", "saja", "aja", "banyak",
  "sedikit", "besar", "kecil", "tinggi", "rendah", "cepat", "lama", "sekarang",
  // AUDIT 30 Nov (continued): command verbs + time units that appear at the
  // START of an announcement line. Measured after the `$TICKER` fix: "Lanjut lagi bang
  // Site 28" -> card "Lanjut", "Untuk kalian yg garap kukdooo" -> "Untuk",
  // "Update Saturn ... 23:59 UTC" -> "UTC". These are all function words, not names.
  "lanjut", "lanjutan", "update", "terbaru", "segera", "nanti", "besok", "kemarin",
  "utc", "wib", "gmt", "est", "pst", "am", "pm", "jam", "menit", "detik", "hari",
  "tanggal", "minggu", "bulan", "tahun", "deadline", "batas", "waktu", "sisa",
  "reminder", "peringatan", "penting", "catatan", "note", "info", "kabar", "berita",
  // AUDIT F1d (30 Nov): Indonesian connectives/adverbs + common English words
  // that became CARD NAMES after the dedup rule was fixed. Measured from 50 opened
  // cards: "Kalo" (tier A!), "Mungkin", "Konteks", "Apdate" (typo of
  // "update"), "EARNED", "Reminder", "Win", "Old". None of these are projects.
  "kalo", "kalau", "mungkin", "konteks", "apdate", "earned", "reminder", "win",
  "old", "update", "telegram", "pancake", "thinking", "thinkers", "sweep",
  "levelup", "supermassive", "siteg", "nagbu", "mungkin", "kayak", "kaya",
  "emang", "memang", "gimana", "bagaimana", "kenapa", "soal", "tentang", "users", "user",
  // AUDIT F1e (30 Nov) — found while DISPLAYING the funnel, not during the audit:
  // "Kode viral terbaru😂 https://site-01.example/..." → a card named
  // "Kode" (the correct SITE-A only appeared as a link). "code" has been on this
  // list from the start; the Indonesian spelling "kode" was missed.
  // "OPEN HYPE https://site-23.example/..." → card "HYPE" because "OPEN" is in
  // NAME_DENY (command word) and "HYPE" slipped through; the project is OpenHype.
  // Once both are generic, the name falls back to the host → "Site-a" / "Site 21", correct.
  "kode", "hype",
]);

const NAME_DENY = new Set([
  "NEW", "LIVE", "TESTNET", "MAINNET", "DEVNET", "AIRDROP", "QUEST", "SEASON", "REWARD", "REWARDS",
  "FAUCET", "WHITELIST", "WAITLIST", "UPDATE", "ALERT", "INFO", "GUIDE", "TASK", "TASKS", "EVM", "NFT",
  "WL", "TGE", "AMA", "CLAIM", "POINTS", "CAMPAIGN", "MINI", "APP", "WEB", "DAPP", "SEPOLIA", "HOLESKY",
  "GOERLI", "AMOY", "ALWAYS", "NEVER", "USE", "WALLET", "HOLD", "BUY", "JOIN", "STAKE", "BRIDGE", "SOURCE",
  "NOTE", "STEP", "TOTAL", "SUPPLY", "MAX", "MIN", "ETH", "BNB", "SOL", "USDT", "USDC", "BTC", "API", "RPC",
  // AUDIT F1 30 Nov — words that slipped through as CARD NAMES in real data:
  // "URL" (Ostia/Rome), "FCFS" (Site 24), "USD" (Jumper), "COM" (Bitget survey).
  // All of these are group-format markers/terms, not project identity.
  "URL", "URI", "LINK", "HERE", "CLICK", "CHECK", "FCFS", "GTD", "OG", "USD", "EUR", "IDR",
  "COM", "NET", "ORG", "IO", "XYZ", "FUN", "AI", "BETA", "ALPHA", "DROP", "FREE", "REF", "CODE",
  "CHAIN", "NETWORK", "PROTOCOL", "FINANCE", "LABS", "DAO", "EXCHANGE", "TOKEN", "COIN",
  // AUDIT F1 follow-up — leading command words also became card names:
  // "Register Site-d Waitlist" -> "Register Site-d", "Update Site-e" -> "Site-e Flash".
  "REGISTER", "UPDATE", "JOIN", "SUBMIT", "SIGN", "CONNECT", "FOLLOW", "SHARE", "DOWNLOAD",
  "START", "PLAY", "ENTER", "GET", "OPEN", "ADD", "TRY", "READ", "MORE", "DETAIL", "DETAILS",
  // plural/variant forms that slipped past GENERIC_WORDS → cards named "Airdrops"
  "AIRDROP", "AIRDROPS", "NEWS", "ALERT", "INFO", "LIST", "UPDATE", "REPORT", "THREAD",
  // AUDIT F1 — technical host labels that slipped through as card names in real data:
  // "forms.gle" -> "Forms", "site-03.example" -> "Api".
  "FORMS", "API", "WWW", "MAIL", "BLOG", "SHOP", "STORE", "HELP", "SUPPORT", "ADMIN",
  // generic Indonesian words that also became names ("Misi seru Airdrop INSTAN" -> "Misi")
  "MISI", "SERU", "INSTAN", "GRATIS", "DAFTAR", "BURUAN", "SEGERA", "CEK", "COBA",
  // AUDIT F1 — Indonesian pronouns/connectives that became card names when group
  // chat text passed the gate: "Kalian masih pada garap Zulti gak bro" -> "Kalian".
  "KALIAN", "UNTUK", "YANG", "DENGAN", "DARI", "PADA", "AKAN", "SUDAH", "BELUM", "BISA",
  "JANGAN", "LAGI", "SAJA", "AJAH", "AJAR", "BRO", "BANG", "MAS", "KAK", "GAN", "MIN",
  "INI", "ITU", "SEMUA", "TAMBAH", "LEVEL", "POINT", "POINTS", "JAM", "HARI", "KALI",
  // AUDIT 30 Nov: "Masih jauh bang token $BASE Jesse belom puas" -> card "Masih".
  "MASIH", "JAUH", "BELOM", "BELUM", "KATANYA", "PUAS", "JESSE",
]);

/** TLDs & host labels that NEVER become project names. */
const TLD_DENY = new Set([
  "com", "net", "org", "io", "xyz", "fun", "ai", "app", "dev", "co", "id", "me", "gg", "so",
  // AUDIT F1 (30 Nov): TLDs of 4+ letters PASSED the `length >= 4` filter in buzzTier and
  // the `isTicker` filter in nameTokens, so cards named "Online"/"Site" could
  // get buzz from every .online/.site domain in the archive. Complete the list.
  // AUDIT F1b: "make" was ONCE added to GENERIC_WORDS (a common English
  // verb) and that was a REGRESSION — make.fun is a real project, and the host label
  // "make" was killed by this list so ecoNameFromUrl("make.fun") = "".
  // English verbs must NOT go on this list; what needs blocking is a
  // word that appears as a CARD NAME, not a word inside a domain.
  "info", "online", "site", "tech", "link", "space", "store", "website", "blog",
  "page", "cloud", "host", "domain", "email", "live", "world", "today", "zone",
  // platform labels/suffixes that often appear as a host, not a project
  "finance", "network", "protocol", "labs", "exchange",
  // AUDIT F1: "forms.gle" -> card "Forms"; "api." -> card "Api".
  "gle", "forms", "api", "www", "mail", "blog", "shop", "store", "help", "support",
  // P1 screener (9 Dec): pronouns NOT yet in GENERIC_WORDS. Measured:
  // the live card "#134 Land" (tier A). "kalian/untuk/garap/..." have been blocked
  // by GENERIC_WORDS since AUDIT F1 — not repeated here.
  "aku", "saya", "kita", "kamu", "gue", "gw", "lu", "lo", "yg", "jadi", "terus",
  "trus", "nah", "oh", "eh", "wah", "loh", "kok", "tapi", "land", "orang", "grup",
  "end", "transfer",
]);

export function firstUrl(text: string): string {
  return text.match(/https?:\/\/[^\s<"')\]]+/)?.[0]?.replace(/[.,)]+$/, "") ?? "";
}

export function extractLinks(text: string): string[] {
  // AUDIT 3 Dec: used to split on spaces + require tokens STARTING with http. A URL
  // glued to an emoji ("➡️https://testnet.litva.example") was lost entirely — the Litva card
  // ended up storing only the docs link. The regex looks for URLs ANYWHERE in the text.
  const out: string[] = [];
  for (const m of (text ?? "").matchAll(/https?:\/\/[^\s<>"')\]]+/gi)) {
    let u = m[0];
    while (u && ".,;:!?)]}".includes(u[u.length - 1])) u = u.slice(0, -1);
    if (u && !out.includes(u)) out.push(u);
  }
  return out;
}

/** The chosen (project) link is always first; the rest follow without duplicates.
 *  The card stores this result, and the UI/validator/builder read links[0]. */
export function primaryFirst(link: string, links: string[]): string[] {
  // Dedup EVERYTHING (not just vs primary). Audit 3 Dec: the first version left
  // duplicates at the tail on backfill union(cur, new) — #191 got docs twice.
  const seen = new Set<string>();
  const out: string[] = [];
  for (const u of [link, ...(links ?? [])]) {
    if (!u || seen.has(u)) continue;
    seen.add(u);
    out.push(u);
  }
  return out;
}

/** Infrastructure URL (bridge/faucet/explorer/social) — not a project identity. */
export function isInfraUrl(u: string): boolean {
  let host = "";
  try {
    host = new URL(u).hostname.toLowerCase();
  } catch {
    return true;
  }
  if (/(^|[.\-])(bridge|faucet|explorer|scan|rpc|docs?|dispensary)([.\-]|$)/.test(host)) return true;
  // Root domain: "co.uk"/"com.br"/"pdf92f5.example" make slice(-2,-1) wrong → an infra URL slips through as project identity.
  const parts = host.split(".");
  const twoPart = new Set(["co", "com", "net", "org", "ac", "gov", "or", "ne"]);
  const root = parts.length >= 3 && twoPart.has(parts[parts.length - 2])
    ? parts[parts.length - 3] ?? ""
    : parts[parts.length - 2] ?? "";
  // AUDIT F1c: generic tools (checker/incinerator/revoke) are NOT project sites —
  // "Check Emlig bang" + sol-incinerator.com/airdrop-checker used to become the card
  // "Emlig". Tools like these are used to CHECK other projects.
  if (/^(sol-incinerator|incinerator|airdrop-checker|wallet-checker|revoke|debank|zapper|tokensniffer|honeypot)$/.test(root)) return true;
  if (/(^|[.\-])(checker|incinerator|revoke)([.\-]|$)/.test(host)) return true;
  return /^(x|twitter|t|telegram|discord|github|medium|mirror|youtu|youtube|opensea|galxe|zealy|layer3|questn|linktr|notion|gitbook|reddit|instagram)$/.test(root);
}

/** PORT V1 parse.ts: quest-platform links carry the project HANDLE in the path.
 *  galxe.com/site-i/campaign/x → "site-i", not "Galxe".
 *  V2 only had a PLATFORM list (drop the link), so opportunities that lived
 *  entirely on galxe/zealy were lost or fell back to the host name. */
const PLATFORM_PATTERNS: Array<{ re: RegExp; nameFrom: (m: RegExpMatchArray) => string }> = [
  { re: /(?:galxe\.com|galaxy\.eco)\/quest\/([A-Za-z0-9_-]{3,})/, nameFrom: (m) => m[1] },
  { re: /(?:galxe\.com|galaxy\.eco)\/([A-Za-z0-9_-]{3,})/, nameFrom: (m) => m[1] },
  // Zealy has TWO forms: /c/<community> and /cw/<community> (the latter is
  // what real links use — zealy.io/cw/mexc/questboard). The old pattern only
  // caught /c/, so the "Zealy x MEXC" card fell through to null.
  { re: /(?:zealy\.io|crew3\.xyz)\/c(?:w)?\/([A-Za-z0-9_-]+)/, nameFrom: (m) => m[1] },
  // AUDIT 30 Nov: the old pattern took ANY FIRST SEGMENT, so
  // layer3.xyz/quests/site-i -> "Quests" and taskonx.example/quest/734227935 ->
  // a number. Platform paths have fixed segments (quests/quest/campaign) that must
  // be skipped; the project handle comes AFTER them, or the first segment when it is not
  // a fixed segment.
  { re: /layer3\.xyz\/(?:quests?|campaigns?|c)\/([A-Za-z0-9_-]{3,})/, nameFrom: (m) => m[1] },
  { re: /layer3\.xyz\/([A-Za-z0-9_-]{3,})\/(?:quests?|campaigns?)/, nameFrom: (m) => m[1] },
  { re: /questn\.com\/(?:q|quest|quests|campaigns?)\/([A-Za-z0-9_-]{3,})/, nameFrom: (m) => m[1] },
  { re: /taskonx\.xyz\/(?:quest|quests|campaigns?|en\/quest)\/([A-Za-z0-9_-]{3,})/, nameFrom: (m) => m[1] },
];

/** Project handle from a quest-platform link, or "" when it is not a platform. */
export function nameFromQuestPlatform(url: string): string {
  for (const p of PLATFORM_PATTERNS) {
    const m = url.match(p.re);
    if (m) {
      const handle = p.nameFrom(m);
      // a generic handle ("c", "campaign", "quest") is not a project name; a numeric ID
      // (taskonx.example/quest/734227935) is not either — that is a quest number, not a project.
      const numeric = /^\d+$/.test(handle);
      if (handle && handle.length >= 3 && !numeric && !GENERIC_WORDS.has(handle.toLowerCase())) {
        return handle.replace(/[-_]+/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
      }
    }
  }
  return "";
}

/** PORT V1 parse.ts ecoNameFromUrl: ecosystem name from the host, parent-name aware.
 *  site-32.example → "Site 10" (not "Swap"); site-12.example with
 *  parent "Site 10" → "Signal". Action labels are only used when no candidate exists. */
const COMMON_HOST_PREFIX = /^(app|testnet|dev|devnet|portal|quest|dashboard|docs|www|play|airdrop|earn|faucet|bridge|swap|stake|farm|vote|mint|launch|exchange|api|forms|mail|blog|shop|store|help|support|admin|rpc|cdn|static|studio|console|platform|hub|center|centre|home|main|site|web|go|get|my|account|user|profile|wallet|trade|trading|market|markets)$/;
const ACTION_HOST_LABEL = /^(swap|exchange|farm|stake|bridge|vote|mint|launch|earn|faucet|quest|task)$/;

export function ecoNameFromUrl(rawUrl: string, parentName = ""): string {
  let labels: string[];
  try {
    labels = new URL(rawUrl).hostname.toLowerCase().replace(/^www\./, "").split(".");
  } catch {
    return "";
  }
  if (labels.length < 2) return "";
  const tokens = parentName.toLowerCase().replace(/[^a-z0-9]+/g, " ").split(" ").filter(Boolean);
  const full = tokens.join("");
  const stripParent = (label: string): string | null => {
    const segs = label.split(/[-_ ]+/).filter(Boolean);
    const kept = segs.filter((s) => {
      const l = s.toLowerCase().replace(/[^a-z0-9]/g, "");
      return !tokens.includes(l) && l !== full;
    });
    if (!kept.length) return null;
    return kept.length === segs.length ? label : kept.join("-");
  };
  const cap = (x: string) => x.replace(/[-_]+/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
  let fallback: string | null = null;
  for (let i = 0; i < labels.length - 1; i++) {
    const label = labels[i];
    if (COMMON_HOST_PREFIX.test(label)) continue;
    if (TLD_DENY.has(label) || GENERIC_WORDS.has(label)) continue;
    const stripped = stripParent(label);
    if (stripped === null) continue;
    if (fallback === null && !ACTION_HOST_LABEL.test(stripped)) fallback = stripped;
    if (ACTION_HOST_LABEL.test(stripped)) continue;
    return cap(stripped);
  }
  return fallback ? cap(fallback) : "";
}

/** Ref/affiliate code in a query param — not a project name.
 *  "site-25.example/earn?ref=AA6F0B3E" used to become the card "AA6F0B3E". */
export function refCodesOf(text: string): Set<string> {
  const out = new Set<string>();
  for (const m of (text ?? "").matchAll(/[?&](?:ref|referral|code|invite|aff|r)=([A-Za-z0-9_-]{3,32})/g)) {
    out.add(m[1].toLowerCase());
  }
  return out;
}

/** Project name from text: an UPPERCASE token followed by a project keyword within 40 chars. */
export function projectNameFromText(text: string): string {
  const head = (text ?? "").replace(/\s+/g, " ").slice(0, 200);
  const refs = refCodesOf(text);
  const re = /\b([A-Z][A-Z0-9]{2,15})\b/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(head))) {
    const tok = m[1];
    if (NAME_DENY.has(tok)) continue;
    // AUDIT F1d (30 Nov): the UPPERCASE-token path did NOT check
    // GENERIC_WORDS — only NAME_DENY. So common words that happened to be
    // written in caps ("EARNED", "USERS", "WIN") slipped through as CARD NAMES even
    // though they were already on the generic word list. Two lists that should agree.
    if (GENERIC_WORDS.has(tok.toLowerCase())) continue;
    // AUDIT 30 Nov: single-word UPPERCASE tokens that are merely Indonesian function
    // words still slip through this path even though they are in GENERIC_WORDS — because
    // that list is checked with `tok.toLowerCase()` while `NAME_DENY`
    // uses capitals. "Untuk kalian yg garap kukdooo" -> card "Untuk".
    // Check again without depending on letter case.
    if (GENERIC_WORDS.has(tok.toLowerCase().trim())) continue;
    if (/^\d+$/.test(tok)) continue;
    // AUDIT F1: a referral/affiliate code is not a project name. "site-25.example/earn?ref=AA6F0B3E"
    // used to become the card "AA6F0B3E" when the project is SITE-B (present on the first line).
    if (refs.has(tok.toLowerCase())) continue;
    // AUDIT F1: a hash/ref code (AA6F0B3E) is not a project name — 6+ chars mixing
    // digits & letters with no vowels. It used to slip through as the card "AA6F0B3E".
    if (/^[0-9A-F]{6,}$/.test(tok) && !/[AEIOUY]/.test(tok.slice(0, 4))) continue;
    const after = head.slice(m.index + tok.length, m.index + tok.length + 40).toLowerCase();
    if (/testnet|mainnet|devnet|airdrop|season|quest|point|campaign|launch|live|whitelist|waitlist|presale|tge/.test(after)) {
      // AUDIT 30 Nov: a token written as `$TICKER` is a TOKEN TICKER, not a
      // project name. "Site 28 giving away $10,000 in $BONK" used to become the card
      // "BONK" when the project is Site 28. Measured: 20 cards named after a ticker.
      // A project name is never written with a dollar prefix.
      if (head[m.index - 1] === "$") continue;
      return tok;
    }
  }
  return "";
}

export const QUEST_TYPES = ["testnet", "mainnet", "quest", "node", "nft", "waitlist", "bounty", "social", "bot", "other"] as const;

/* Quest type from text — PORT V1 news.ts:guessQuestType (30 Nov).
 * Order = precedence, not taste: the most SPECIFIC signal first, the
 * weakest signal (social) last. V2 previously put `waitlist` first
 * and `social` before `quest`, plus used BARE words
 * (`telegram`, `like`, `join`, `bot`, `task`) — measured 70/165 cards (42.4%)
 * mis-categorised: "Join telegram" became social, quests turned into social.
 * Social words now MUST be word-bounded and may not merely mention a
 * platform. */
export function guessQuestType(text: string): string {
  const t = text.toLowerCase();
  if (/\bnode\b|\bvalidator\b/.test(t)) return "node";
  if (/testnet|devnet|faucet|sepolia|base sep|holesky|amoy/.test(t)) return "testnet";
  if (/mainnet/.test(t)) return "mainnet";
  // Bug bounty — the most specific signal (platform + phrase), before any label.
  // Without this, 67 `other` cards swallowed every bounty (12 Dec).
  if (/immunefi|sherlock|cantina|hackenproof|code4rena|bug ?bounty|bug-bounty|hackathon/.test(t)) return "bounty";
  // A LEADING LABEL wins over event metadata. Aggregator templates always
  // put the label first: "New Waitlist: X ➖ Complete All Task ➖ Submit EVM
  // Address ➖ Supply : 3,000 ➖ Mint Price : Free ➖ Mint Date : TBA". Without
  // this rule, the generic `mint`/`supply` words at the tail let the nft block win —
  // measured 6 `new` cards became `nft` while 13 sibling cards (IDENTICAL
  // template) were stored as `waitlist`. Inconsistent on the same text = a defect.
  // Narrow: PREFIX only. "waitlist" mid-text = a step inside another
  // flow (#22 Site-h "New Whitelist: … click on waitlist" = NFT whitelist)
  // or just news (#108 "86 moved up from the waitlist" = checker).
  const lead = t.replace(/^[\s\[(]*/, "").replace(/^(new|update|hot|breaking)[\s:!-]+/, "");
  if (/^waitlist\b/.test(lead)) return "waitlist";
  if (/^whitelist\b/.test(lead)) return "nft";
  // WL/mint NFTs are everywhere — check before quest/waitlist so "whitelist mission" cannot misfile
  if (/\bnft\b|freemint|\bwl\b|whitelist|\bmint\b|opensea|magiceden|collection|reveal/.test(t)) return "nft";
  if (/galxe|zealy|layer3|crew3|questn|taskonx|\bquests?\b|\bmissions?\b|weekly tasks?|season \d|week \d|\bcampaigns?\b/.test(t)) return "quest";
  if (/waitlist|early access|daftar tunggu|\bform\b|registrasi|\bdaftar\b|\bregister\b|sign.?up/.test(t)) return "waitlist";
  if (/telegram (mining )?bot|\bminer\b|tap.?to.?earn/.test(t)) return "bot";
  if (/follow|retweet|\brt\b|socials|\bkyc\b|connect.{0,20}(account|x\b|telegram|tg\b)|\blike\b|\bcomment\b/.test(t)) return "social";
  return "other";
}

export function normName(s: string): string {
  return (s ?? "").toLowerCase().replace(/[^a-z0-9]/g, "");
}

/** Tokens that do NOT prove two cards are one project.
 *  AUDIT F1d (30 Nov): the token-overlap path in sameProjectName used ALL
 *  name tokens, including words that describe the SHAPE of an event rather than
 *  its identity. Measured on real data: "Site-g Checker" vs "Site 18
 *  Checker" were treated as one project because both carry the token "checker" —
 *  and since poll dedup runs over cards already stored, the SECOND card
 *  was dropped without a trace. Five real cards were lost this way (Checker x3,
 *  Survey x2). Overlap is only valid when the token is distinctive. */
const DEDUP_STOP = new Set([
  "checker", "survey", "test", "vote", "voice", "week", "frames", "raffle", "still",
  "stages", "stage", "genesis", "applications", "application", "confirmed", "special",
  "funds", "fund", "reminder", "remind", "clusters", "cluster", "maintenance", "update",
  "launch", "launchpad", "airdrop", "testnet", "mainnet", "quest", "campaign", "season",
  "reward", "rewards", "points", "point", "mint", "whitelist", "waitlist", "presale",
  "tge", "listing", "snapshot", "allocation", "claim", "drop", "free", "live", "beta",
  "alpha", "early", "access", "event", "program", "task", "tasks", "daily", "round",
  "phase", "sale", "stake", "staking", "farm", "farming", "node", "validator", "trial",
  "preview", "prelaunch", "pre", "post", "day", "week1", "week2", "batch", "wave",
  // AUDIT 1 Dec (measured): COMMON NOUNS in crypto are not proof for dedup.
  // "LF Wallet" vs "Site-f" were treated as one project because the token "wallet" is contained
  // in "site-f" — two different projects, the second card dropped without a trace.
  "wallet", "wallets", "exchange", "dex", "swap", "bridge", "games", "game",
  "hub", "club", "zone", "space", "world", "app", "dapp", "market", "markets",
]);

/** Same project: two-way containment; names <4 chars = exact match only (the "MCP" lesson).
 *  Plus distinctive-token overlap (the v1 S6 grouping lesson: "Glyph FCFS" vs "Glyph Early
 *  Access" are not mutual containment yet are one project — shared token "glyph").
 *  AUDIT F1d: event-shaping tokens (DEDUP_STOP) must NOT count as proof. */
export function sameProjectName(a: string, b: string): boolean {
  const x = normName(a);
  const y = normName(b);
  if (x.length < 4 || y.length < 4) return x.length >= 3 && x === y;
  if (x.includes(y) || y.includes(x)) return true;
  const tx = nameTokens(a).filter((t) => !DEDUP_STOP.has(t));
  const ty = nameTokens(b).filter((t) => !DEDUP_STOP.has(t));
  if (!tx.length || !ty.length) return false;
  return tx.some((t) => ty.includes(t));
}

/** Channel/infra host — not a project identity, do not use it for dedup. */
const HOST_INFRA = new Set([
  "x.com", "twitter.com", "t.me", "telegram.me", "discord.com", "discord.gg", "youtube.com", "youtu.be",
  "github.com", "medium.com", "mirror.xyz", "opensea.io", "galxe.com", "zealy.io", "layer3.xyz",
  "linktr.ee", "notion.so", "gitbook.io", "reddit.com", "instagram.com", "play.google.com",
  "docs.google.com", "forms.gle", "drive.google.com", "zohopublic.com.cn", "taskonx.example",
]);

/** Project host from URL — used by dedup so two differently-named cards for the same
 *  site (ATLAS vs Site 14, TRAC vs TNK vs TAP on faucet.trac.network)
 *  do not slip through as duplicate cards. AUDIT F1: dedup used names only → 16 hosts
 *  had >1 card. */
export function projectHost(url: string): string {
  try {
    const h = new URL(url).hostname.toLowerCase().replace(/^www\./, "");
    if (HOST_INFRA.has(h)) return "";
    // AUDIT F1d (30 Nov): faucet/bridge/explorer/scan/rpc = INFRASTRUCTURE, not
    // project identity — and it used to strip the prefix then use the root, so
    // faucet.giva.example became "site-14.example" and TWO DIFFERENT PROJECTS using the
    // same network faucet counted as one. Measured: the "Site-b" card was dropped
    // because "Site-c" already had faucet.giva.example. Dropping this dedup does
    // make TRAC/TNK/TAP show up as three cards (they share
    // faucet.trac.network) — that is a COSMETIC duplicate that can be merged by hand,
    // far cheaper than erasing real projects without a trace.
    if (/^(faucet|bridge|explorer|scan|rpc|dispensary|swap)\./.test(h)) return "";
    // testnet./app./portal. = a function subdomain of the SAME project
    return h.replace(/^(testnet|app|portal|earn|airdrop|task|quest)\./, "");
  } catch {
    return "";
  }
}

/** Root of an INFRASTRUCTURE host (faucet./bridge./explorer./scan./rpc.).
 *  AUDIT F1d (30 Nov): this signal is WEAK. Two different projects often use
 *  the same network faucet — measured: "Site-c" (p202f09.example) and "Site-b"
 *  (site-25.example) both link faucet.giva.example, and because the host is stripped
 *  to "site-14.example", the Site-b card was dropped without a trace. But this signal is also
 *  the ONLY one that unites TRAC/TNK/TAP (faucet.trac.network).
 *  The distinguisher: whether that faucet root belongs to the project itself. So the weak
 *  host is only used when its root appears in one of the card names. */
export function weakHost(url: string): string {
  try {
    const h = new URL(url).hostname.toLowerCase().replace(/^www\./, "");
    const m = h.match(/^(?:faucet|bridge|explorer|scan|rpc|dispensary|swap)\.(.+)$/);
    if (!m) return "";
    const root = m[1].split(".").slice(-2, -1)[0] ?? "";
    return root.length >= 3 ? root : "";
  } catch {
    return "";
  }
}

/** AGREGATOR / exchange channel handles — not project identity.
 *  Measured evidence (internal tracker diag): these handles appear as
 *  "Source:" on MANY cards with different project names (aggairdrop1, 9 messages
 *  → Site 11, MBTC, SITE 9, Canton; bitget → Bitget, NVDA). If these handles
 *  were used as identity proof, every card from that channel would become one. */
const SOCIAL_AGG = new Set([
  "aggairdrop1", "aggairdrop2", "aggairdrop5", "aggairdrop4", "aggairdrop6",
  "bitget", "binance", "okx", "bybit", "gate_io", "mexc", "kucoin", "coinbase",
  "airdrop", "airdrops", "crypto", "web3", "defi", "nft",
]);

/** SOCIAL identity from a URL — the project handle on platforms that do
 *  not carry the project name in the host.
 *  Root cause (30 Nov): `projectHost("https://x.com/voicecc/status/1")` = ""
 *  by design (x.com is not a project identity), so two cards that ONLY
 *  link the same X post were never seen as duplicates. Measured:
 *  4 live duplicate pairs in the DB (#68/#158 voicecc, #76/#132 SampleBot,
 *  #128/#150 saturn_credit, #135/#153 polyx_market).
 *  Conservative rule:
 *   - X/Twitter: handle = identity (except the aggregators above).
 *   - t.me: ONLY a mini-app (`?startapp=`/`?start=`) counts as identity. A
 *     channel post `t.me/<channel>/<id>` = aggregator channel → not an identity.
 *   - Other platforms: "" (the host is already handled by projectHost). */
export function socialIdentity(url: string): string {
  let u: URL;
  try {
    u = new URL(url);
  } catch {
    return "";
  }
  const host = u.hostname.toLowerCase().replace(/^www\./, "");
  const seg = (n: number) => (u.pathname.split("/")[n] ?? "").toLowerCase();
  if (host === "x.com" || host === "twitter.com") {
    const h = seg(1);
    // i/status, intent/..., home — not a project handle
    if (!h || h === "i" || h === "intent" || h === "home" || h === "share") return "";
    if (SOCIAL_AGG.has(h)) return "";
    return `x:${h}`;
  }
  if (host === "t.me" || host === "telegram.me") {
    const h = seg(1);
    if (!h || SOCIAL_AGG.has(h)) return "";
    // mini-app = the entry point of the project app; channel post = aggregator archive
    if (!/[?&]start(app)?=/.test(u.search)) return "";
    return `tg:${h}`;
  }
  return "";
}

/** Combined dedup: same name OR same project host. */
export function sameProject(a: { name: string; links: string[] }, b: { name: string; links: string[] }): boolean {
  // AUDIT 1 Dec (measured): normName containment WITHOUT a length condition merged
  // DIFFERENT projects — "Base" ⊂ "BasePaint" (bridge.base.org vs basepaint.xyz)
  // and "FISH" ⊂ "Tonfish FEED" counted as one, so the second card was dropped without
  // a trace. But containment is also the only thing that unites "SITE-J" ⊂
  // "Site 11". The distinguisher: structural evidence. So containment with a short
  // side < 6 chars is only valid when the PROJECT HOST is the same. Social identity and
  // shared tokens are NOT repeated here — both already have their own blocks
  // below, and repeating them makes this line untestable (a mutant that
  // deletes it passes because another block covers for it). One rule, one place.
  const nx = normName(a.name);
  const ny = normName(b.name);
  const shortName = Math.min(nx.length, ny.length);
  const containment = shortName >= 4 && (nx.includes(ny) || ny.includes(nx));
  const exactShort = shortName >= 3 && shortName < 4 && nx === ny;
  const ha0 = new Set(a.links.map(projectHost).filter(Boolean));
  const hb0 = new Set(b.links.map(projectHost).filter(Boolean));
  const hostSame0 = [...ha0].some((h) => hb0.has(h));
  if (exactShort) return true;
  if (containment && (shortName >= 6 || hostSame0)) return true;
  // The cards "Site 11" vs "SITE-J First" are not caught by name containment
  // ("gama" < 4 chars → the minimum length rule), yet are clearly one project.
  // Compare name tokens that contain each other whole (≥4 chars) — not free
  // substrings, so "Tap" cannot stick to "Site 31".
  //
  // AUDIT 30 Nov (finding during apply): token-prefix also glued together DIFFERENT
  // projects that happen to share a prefix — "Zero Guy" ⊂ "Zeroni" (pe31d81.example
  // vs zeroni.art). Rule tightened: a short token (4–5 chars) may only
  // match EXACTLY, or be contained as a PREFIX of another token whose length is
  // ≥ short token + 3 ("gama"→"site-j" 5 vs 9 = ok; "zero"→"zeroni" 4 vs 6
  // = rejected). Tokens ≥6 chars may still contain each other freely.
  const ta = nameTokens(a.name).filter((t) => !DEDUP_STOP.has(t) && t.length >= 4);
  const tb = nameTokens(b.name).filter((t) => !DEDUP_STOP.has(t) && t.length >= 4);
  const tokenMatch = (x: string, y: string): boolean => {
    if (x === y) return true;
    const [short, long] = x.length <= y.length ? [x, y] : [y, x];
    // containment is only valid when the short token itself is already distinctive (≥6 chars):
    // "site-k" ⊂ "site-k" yes; "zero" ⊂ "zeroni" NO (those are two projects).
    if (short.length >= 6 && long.includes(short)) return true;
    // prefix with a gap ≥3: "gama" → "site-j" yes; "zero" → "zeroni" no.
    return long.startsWith(short) && long.length - short.length >= 3;
  };
  if (ta.length && tb.length && ta.some((x) => tb.some((y) => tokenMatch(x, y)))) return true;
  const ha = new Set(a.links.map(projectHost).filter(Boolean));
  const hb = new Set(b.links.map(projectHost).filter(Boolean));
  for (const h of ha) if (hb.has(h)) return true;
  // Social identity: two cards linking the SAME project handle
  // (x.com/<handle> or the t.me/<bot>?startapp= mini-app) = one project even when
  // the host is empty. Aggregators are excluded in socialIdentity().
  const sa = new Set(a.links.map(socialIdentity).filter(Boolean));
  const sb = new Set(b.links.map(socialIdentity).filter(Boolean));
  for (const s of sa) if (sb.has(s)) return true;
  // infrastructure host = weak signal: only valid when its root belongs to one
  // of the projects (the root appears in a card name).
  const wa = new Set(a.links.map(weakHost).filter(Boolean));
  const wb = new Set(b.links.map(weakHost).filter(Boolean));
  if (!wa.size && !wb.size) return false;
  const rootOf = (host: string) => host.split(".")[0] ?? "";
  // AUDIT F1d: the "same faucet root + root appears in the name" rule was REMOVED. Project
  // names often mention the CHAIN NAME, not faucet ownership: "SITE-B GIVA"
  // contains "giva" because that is the network it runs on, and that rule
  // made Site-c & Site-b look like one project when they are two different sites.
  // What remains is only structural evidence: one side is the faucet, the other a
  // project host with the same root (TRAC: faucet.trac.network vs trac.network).
  for (const h of wa) if ([...hb].some((x) => rootOf(x) === h)) return true;
  for (const h of wb) if ([...ha].some((x) => rootOf(x) === h)) return true;
  return false;
}

/** Name marker tokens — buzz uses these; group jargon is dropped by GENERIC_WORDS. */
export function nameTokens(name: string): string[] {
  const out = new Set<string>();
  // parenthesised content = alias/ticker, almost always a strong marker: (Dachain), (DAC)
  for (const paren of name.matchAll(/\(([^()]+)\)/g)) {
    for (const w of paren[1].match(/[A-Za-z0-9]+/g) ?? []) {
      const lw = w.toLowerCase();
      if (lw.length >= 2 && !GENERIC_WORDS.has(lw)) out.add(lw);
    }
  }
  // PORT V1 (30 Nov): ordinary words — all-caps ones (tickers, e.g. "DAC Quantum")
  // pass even when short; normal words need >= 4 letters and must not be generic.
  // HONEST NOTE: V1 let "COM" through too (isTicker accepts 2-6 caps chars),
  // so this TLD hole is INHERITED, not a pure regression. What closes it is TLD_DENY
  // below (a V2 addition). Without it \bcom\b matches EVERY .com domain
  // in the archive → the "Com" card gets tier S without anyone mentioning that project.
  const stripped = name.replace(/\([^()]*\)/g, " ");
  for (const w of stripped.match(/[A-Za-z0-9]+/g) ?? []) {
    const lw = w.toLowerCase();
    if (GENERIC_WORDS.has(lw)) continue;
    if (TLD_DENY.has(lw)) continue; // TLD/host label is not a project marker
    const isTicker = /^[A-Z0-9]{2,6}$/.test(w);
    if (isTicker || lw.length >= 4) out.add(lw);
  }
  // V1 fallback: the name really is only generic words ("Quantum") — use it as is,
  // but still drop TLDs so "Com" does not become a buzz token.
  // AUDIT F1 (30 Nov): this fallback did NOT check GENERIC_WORDS, so
  // nameTokens("kalian") returned ["kalian"] even though that word is on the list —
  // the guard in buzzTier is what blocked it, not nameTokens. Two layers covering
  // for each other made the first layer's test vacuous. Now consistent.
  if (!out.size) {
    for (const w of name.match(/[A-Za-z0-9]+/g) ?? []) {
      const lw = w.toLowerCase();
      if (w.length >= 3 && !TLD_DENY.has(lw) && !GENERIC_WORDS.has(lw)) out.add(lw);
    }
  }
  return [...out];
}

export interface BuzzInput {
  text: string;
  chat: string;
  reactions: number;
  replies: number;
}

/** Buzz tier from mention spread across the archive — buzz only RAISES, it never decides. */
export function buzzTier(name: string, archive: BuzzInput[]): "S" | "A" | "B" | "C" | null {
  const tokens = nameTokens(name);
  if (!tokens.length) return null;
  // AUDIT F1 (30 Nov): generic/short tokens create FAKE buzz. `\bcom\b` matches
  // EVERY .com domain in the archive → the "Com" card gets tier S without anyone
  // mentioning that project. Buzz is only valid when the token is distinctive.
  // AUDIT F1 (30 Nov): the `length >= 4` filter dropped VALID short project names
  // (KAI/Kaisar, PEX, MMIX, Law, IPX), costing 12 cards their tier. Length
  // is not the right measure — what separates a project name from a common word is
  // SPECIFICITY: how many messages contain that word. "kalian" appears in
  // hundreds of messages; "pex" in a few. Use document frequency.
  const df = (t: string): number => {
    const re = new RegExp(`\\b${t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\b`, "i");
    let n = 0;
    for (const r of archive) if (re.test(r.text)) n++;
    return n;
  };
  const total = Math.max(1, archive.length);
  const usable = tokens.filter((t) => {
    if (TLD_DENY.has(t) || GENERIC_WORDS.has(t)) return false;
    if (t.length < 3) return false;
    // AUDIT F1 (30 Nov): the 25% threshold is WRONG for this corpus. Common Indonesian
    // words ("kalian" 4.2%, "untuk" 3.8%, "buat" 5.7%) sit far below 25% because the
    // archive is dominated by English, so a high threshold catches nothing.
    // What actually distinguishes is the word list (GENERIC_WORDS), not frequency.
    // df is only the last net, and ONLY on a large enough archive: on an archive of
    // 20 messages, a project discussed in every message still has df 100% — a relative
    // threshold there kills real projects (6 old tests failed because of this).
    if (total < 100) return true;
    return df(t) / total < 0.08;
  });
  if (!usable.length) return null;
  const regexes = usable.map((t) => new RegExp(`\\b${t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\b`, "i"));
  let msgs = 0, reacts = 0, replies = 0;
  const chats = new Set<string>();
  for (const r of archive) {
    if (!regexes.some((re) => re.test(r.text))) continue;
    msgs++;
    chats.add(r.chat);
    reacts += r.reactions;
    replies += r.replies;
  }
  if (!msgs) return null;
  const buzz = msgs * 2 + chats.size * 6 + reacts + replies * 3;
  if (chats.size >= 3 && replies >= 4000 && buzz >= 20000) return "S";
  if ((chats.size >= 3 && replies >= 300) || replies >= 1000) return "A";
  if (msgs >= 2 || buzz >= 10) return "B";
  return "C";
}

export interface ScreenVerdict {
  name: string;
  link: string;
  links: string[];
  tier: "S" | "A" | "B" | "C";
  quest_type: string;
}

/** Card from pure heuristics — zero LLM. null = not an opportunity. */
/** Name fallback from text — PORT V1 (30 Nov). Used by two paths: the normal one and
 *  the "all links are platform links" one. V2 lacked it, so messages without an
 *  ALL-CAPS token fell back to the host name (card "Google" from play.google.com). */
function nameFromTextFallback(text: string): string {
  // Normalise whitespace first — group text is full of double newlines; without this
  // the name can come out as "Rome\n\nOstia".
  const flat = (text ?? "").replace(/\s+/g, " ").trim();
  const KM = "airdrop|testnet|mainnet|devnet|quest|quests|whitelist|waitlist|presale|campaign|points?|incentiv\\w*|season|mint|launch|survey|checker|exchange|wallet|protocol|network|finance|labs";

  const accept = (cand: string): string => {
    const c = cand.replace(/\s+/g, " ").trim();
    if (!c) return "";
    if (NAME_DENY.has(c.toUpperCase())) return "";
    if (TLD_DENY.has(c.toLowerCase())) return "";
    if (GENERIC_WORDS.has(c.toLowerCase())) return "";
    return c;
  };

  // 1) A run of Capitalised words at the start of the text, dropping generic words
  //    ("Check", "Email"), keeping at most 2 words. "Claude Duet Check Email Whitelist" → "Claude Duet".
  // AUDIT F1: use the FIRST LINE only. `flat` used to join every line, so
  // "Update Site-e\n\nFlash Quest Live on Krain" became "Site-e Flash" — two
  // pieces of different titles spliced into one fake name.
  const line1 = (text ?? "").split(/\n+/).map((l) => l.trim()).find((l) => l.length > 0) ?? "";
  const head = line1.match(/^\s*(?:[Uu]pdate\s+|\[[^\]]*\]\s*)?((?:[A-Z][A-Za-z0-9]{2,20}\s*){1,4})/);
  if (head) {
    const words = head[1].trim().split(/\s+/).filter((w) => {
      const lw = w.toLowerCase();
      // command words ("Register", "Update") are not part of a project name
      return !NAME_DENY.has(w.toUpperCase()) && !GENERIC_WORDS.has(lw) && !TLD_DENY.has(lw);
    });
    // Take the first word; the second word ONLY if that 2-word phrase appears whole
    // in the text as a proper name (not a sentence continuation). "Site-e Flash" was wrong
    // because "Flash" belongs to another title — the project is "Krain" (typo in the text).
    for (const n of [2, 1]) {
      const cand = words.slice(0, n).join(" ");
      const ok = accept(cand);
      if (ok) return ok;
    }
  }

  // 1b) The label : name pattern — "New Airdrops : PEX Coin", "Reward : FCFS".
  //     The project name sits AFTER the colon; without this the generic label is
  //     caught ("Airdrops") because it is the first word on the line.
  // Take the full phrase (max 3 words) — "Dead Letter Club" whole, not "Dead".
  const afterColon = line1.match(/[:：]\s*((?:[A-Z][A-Za-z0-9]{2,20})(?:\s+[A-Z][A-Za-z0-9]{2,20}){0,2})/);
  if (afterColon) {
    const words = afterColon[1].trim().split(/\s+/);
    for (let n = words.length; n >= 1; n--) {
      const ok = accept(words.slice(0, n).join(" "));
      if (ok) return ok;
    }
  }

  // 2) A proper name right before a project keyword ("Site 10 testnet live").
  const kw = flat.match(new RegExp(`\\b([A-Z][A-Za-z0-9]{2,20})\\s+(?:${KM})\\b`));
  if (kw) {
    const ok = accept(kw[1]);
    if (ok) return ok;
  }

  // 3) The "X ... is live/here/open" pattern ("Vicehood Checker Is Live").
  //    No /i flag so the name stays STRICTLY capitalised; the keywords are written
  //    case-tolerant by hand because group text is often Title Case.
  const live = flat.match(/^\s*(?:[Uu]pdate\s+|\[[^\]]*\]\s*)?([A-Z][A-Za-z0-9]{2,20}(?:\s+[A-Z][A-Za-z0-9]{2,20})?)\s+[A-Za-z0-9 ]{0,24}?\b[Ii]s\s+(?:[Ll]ive|[Hh]ere|[Oo]pen|[Bb]ack)\b/);
  if (live) {
    const ok = accept(live[1]);
    if (ok) return ok;
  }

  return "";
}

/** Marker of the ABSENCE of announcement structure — group chat.
 *  AUDIT F1: a keyword gate CANNOT be used here. OPPO_GATE and the
 *  ANNOUNCE list share 13 of 22 keywords ("airdrop", "testnet", "quest",
 *  "points", "faucet", "campaign", "whitelist", "waitlist", "mainnet", "tge",
 *  "presale", "task", "mint"), so the second gate almost never rejects anything
 *  that already passed the first. What separates chat from an announcement is NOT
 *  keywords, but the SHAPE of the message:
 *   - announcement: short title line + link, often with newlines & bullets
 *   - chat: one long block of prose with no line breaks, personal pronouns,
 *     greetings ("bro", "bang", "kalian"), and a link in the MIDDLE of a sentence
 *  So: reject when most of the text is free-flowing prose with no structure. */
const CHAT_MARKER = /\b(bro|bang|mas|kak|gan|min|kalian|kita|saya|aku|gue|gw|lu|lo|kamu|nih|sih|dong|deh|kan|ya|yah|gak|nggak|engga|aja|ajah|banget|bgt)\b/i;

export function looksLikeChat(text: string): boolean {
  const t = (text ?? "").trim();
  if (!t) return true;
  const lines = t.split(/\n+/).map((l) => l.trim()).filter(Boolean);
  // BUG (audit 30 Nov): `hasBullet` used to include `lines.length >= 2`, so a
  // 2-line message was ALWAYS considered bulleted and this gate was effectively dead — it only
  // rejected 2 of 511 messages. A bullet must really be a bullet, not merely
  // "there is a newline".
  const longest = Math.max(...lines.map((l) => l.length));
  const hasMarker = CHAT_MARKER.test(t);
  const BULLET = /^[\s]*[-•*➖➡️🪂🎁🏷️💸🔥✅☑️▪︎◦]/u;
  const bulletLines = lines.filter((l) => BULLET.test(l)).length;
  const hasBullet = bulletLines >= 2;
  // Social links (t.me/x.com) on their own line are NOT announcement structure — that is
  // how people forward group chat. Announcements link the project site.
  const onlySocialLinks = lines.length > 0 &&
    lines.filter((l) => /https?:\/\//.test(l)).every((l) => /t\.me\/|telegram\.me\/|x\.com\/|twitter\.com\//.test(l));
  // An announcement never STARTS with a personal pronoun / greeting.
  // "Masih jauh bang token $BASE Jesse belom puas" -> card "Masih".
  const LEAD_PRONOUN = /^\s*(masih|untuk|kalian|kita|saya|aku|gue|gw|lu|lo|kamu|yg|yang|jadi|terus|trus|nah|oh|eh|wah|loh|kok|kan|tapi|soalnya|makanya|padahal|kayaknya|kayanya|menurut|btw|bener|benar)\b/i;
  // AUDIT F1c: a first line that ADDRESSES A PERSON at the end ("Check Emlig bang",
  // "Lanjut lagi bang Site 28") is chat. An announcement greets the audience
  // ("Halo semua") or does not greet at all — it never closes the title
  // line with an individual greeting.
  const ADDRESS_TAIL = /\b(bang|mas|bro|kak|min|gan|sis|guys)\b\s*[,!.]?\s*$/i;
  // AUDIT 30 Nov: every "chat" rule below uses the SHAPE of the message, and that
  // shape is the same for chat and for an announcement written casually.
  // One difference: an announcement links the PROJECT PAGE. Measured — "Saya
  // reminder lagi Buat kalian yg Ikut Garap Oren ... https://site-31.example/airdrop"
  // was dropped as chat when it was a real opportunity (V1 caught it).
  // So: if there is a PROJECT PAGE link (not social, not platform, not a
  // tool/infra like sol-incinerator), this is not chat — let the keyword
  // gate + name decide. Without a project link, the old rules apply in full.
  const hasProjectLink = lines.some((l) =>
    (l.match(/https?:\/\/[^\s<>"')\]]+/g) ?? []).some(
      (u) =>
        !/t\.me\/|telegram\.me\/|x\.com\/|twitter\.com\/|youtu/i.test(u) &&
        !/play\.google\.com|apps\.apple\.com|docs\.google\.com|forms\.(gle|office)|drive\.google\.com|zohopublic|surveymonkey|typeform|notion\.(so|site)|gitbook\.io|medium\.com|substack\.com|linktr\.ee|opensea\.io|magiceden\.io|galxe\.com|zealy\.io|layer3\.xyz|taskonx\.xyz|questn\.com|gleam\.io|airdrop\.io/i.test(
          u,
        ) &&
        !isInfraUrl(u),
    ),
  );
  if (ADDRESS_TAIL.test(lines[0] ?? "") && lines.length <= 4 && !hasProjectLink) return true;
  if (LEAD_PRONOUN.test(t) && !/^\s*[-•*➖➡️🪂🎁🏷️💸🔥✅☑️▪︎◦]/u.test(t) && !hasProjectLink) return true;
  // Long free-flowing prose + greeting/pronoun without bullets = chat.
  if (longest > 120 && hasMarker && !hasBullet && !hasProjectLink) return true;
  // Long prose whose only links are social = chat, even with newlines.
  if (longest > 120 && onlySocialLinks && !hasBullet) return true;
  // A single >200 char block with no bullet structure is not an announcement either.
  if (longest > 200 && !hasBullet && !hasProjectLink) return true;
  return false;
}

/** A MARKET link (DEX/chart/pair) is NOT a project page.
 *  Evidence 1 Dec: the message "$LABR ... Register: t.me/LabradorHashBot/app?startapp=..."
 *  included the line "📌 Market : https://app.ston.fi/swap?..." — that link
 *  was used as the project page and the card was born named "Ston", when
 *  Ston is the DEX where the token trades, not the project.
 *  Only exchange/chart hosts WHOSE path points at a pair/swap/chart count;
 *  the exchange home page may still be the project page. */
const MARKET_HOST = /(^|\.)(ston\.fi|dexscreener\.com|geckoterminal\.com|birdeye\.so|dextools\.io|ave\.ai|coingecko\.com|coinmarketcap\.com|tradingview\.com|jupiter\.ag|raydium\.io)$/;
export function isMarketLink(url: string): boolean {
  try {
    const u = new URL(url);
    if (!MARKET_HOST.test(u.hostname.toLowerCase())) return false;
    return /\/(swap|trade|chart|charts|market|markets|token|tokens|price|pair|pairs)\b/i.test(u.pathname);
  } catch {
    return false;
  }
}

/** Project name from a Telegram mini-app handle (t.me/<NameBot>/app?startapp=...).
 *  Evidence 1 Dec: "$LABR ... Register: t.me/LabradorHashBot/app?startapp=..." —
 *  the only project marker in that message is the bot handle; without this the name
 *  came from the market link and the card was misnamed. "Bot" is dropped, CamelCase
 *  is split to stay readable ("LabradorHash" → "Labrador Hash"). */
export function nameFromTelegramApp(url: string): string {
  let u: URL;
  try {
    u = new URL(url);
  } catch {
    return "";
  }
  const host = u.hostname.toLowerCase().replace(/^www\./, "");
  if (host !== "t.me" && host !== "telegram.me") return "";
  // The ORIGINAL letter case is preserved until CamelCase splitting — if the
  // handle were lowercased first, "LabradorHash" becomes "labradorhash" and
  // the word boundary is lost (card born named "Labradorhash").
  const handle = u.pathname.split("/")[1] ?? "";
  // MUST end in "bot": channels/groups (t.me/onlytg, t.me/siteofficial) are not
  // project apps — without this requirement a channel name becomes the project name
  // and a card that should be null is born instead.
  if (!/bot$/i.test(handle)) return "";
  const raw = handle.replace(/bot$/i, "");
  if (!raw || raw.length < 3) return "";
  const core = raw.toLowerCase();
  if (GENERIC_WORDS.has(core) || SOCIAL_AGG.has(core)) return "";
  const words = raw.replace(/[-_]+/g, " ").split(" ").filter(Boolean);
  const spaced = words
    // Two word boundaries: lowercase→uppercase (LabradorHash) AND acronym→word
    // (LFWallet → "LF Wallet"). Without the second, "LFWallet" passes through whole.
    .flatMap((w) => w.replace(/([a-z0-9])([A-Z])/g, "$1 $2").replace(/([A-Z]+)([A-Z][a-z])/g, "$1 $2").split(" "))
    .filter(Boolean)
    // "Airdrop"/"App"/"Official" in a handle are not part of the project name —
    // "LFWallet_AirdropBot" must become "LF Wallet", not "Lfwallet Airdrop".
    .filter((w) => !GENERIC_WORDS.has(w.toLowerCase()));
  if (!spaced.length) return "";
  return spaced
    .map((w) => (w.length <= 3 && w === w.toUpperCase() ? w : w.charAt(0).toUpperCase() + w.slice(1).toLowerCase()))
    .join(" ");
}

/** Project hosts the operator NEVER works on — hard block.
 *  AUDIT 7 Dec: the operator rejects every Galxe job. Hosts galxe.com / p7987ff.example /
 *  galaxy.eco (project link = Galxe) are dropped by the screener; TINA (tina-galxe.
 *  heptone.io) is NOT affected — its host is heptone.io, not Galxe. */
const DENY_HOST = /(^|\.)(galxe|g\.xyz|galaxy\.eco)(\.|$)/;
export function isDeniedHost(url: string): boolean {
  try {
    return DENY_HOST.test(new URL(url).hostname.toLowerCase());
  } catch {
    return false;
  }
}

/** A name that is not a project identity: ref code, hash, TLD, or a pronoun/common
 *  word. Exported so it can be tested directly (the chat-gate path masks these
 *  name cases in the original message). */
export function isJunkName(name: string, refs: Set<string>): boolean {
  return (
    refs.has(name.toLowerCase()) ||
    (/^[0-9A-F]{6,}$/.test(name) && !/[AEIOUY]/.test(name.slice(0, 4))) ||
    TLD_DENY.has(name.toLowerCase()) ||
    GENERIC_WORDS.has(name.toLowerCase())
  );
}

/** Digest/recap = ONE message containing MANY projects ("Daily Recap ASC", "AIRDROP
 *  TODAY …"). If let through, cards named "ASC"/"YESTERDAY" are born (measured
 *  in the P0 simulation). This gate holds them back; the LLM split lane comes later. */
const DIGEST = /daily recap|\bairdrop today\b|\brecap\b|roundup|yesterday\b[\s\S]{0,80}\btoday\b/i;
export function looksLikeDigest(text: string): boolean {
  return DIGEST.test(text ?? "");
}

/** The last gate that rejected a message — read by poll for the screen_rejects table.
 *  Node runs one thread per request, so a single module variable is enough. */
let LAST_GATE = "";
export const lastGate = (): string => LAST_GATE;

export function screenMessage(text: string, archive: BuzzInput[], hiddenLinks?: string[]): ScreenVerdict | null {
  LAST_GATE = "";
  // P0 screener (9 Dec): "link button" URLs are not in the text — inject before the gate.
  // Measured: 17/79 messages rejected as "no URL" actually had a URL in entities.
  const hidden = (hiddenLinks ?? []).filter((u) => /^https?:\/\//i.test(u));
  // Only when the text truly has no URL: otherwise the extra link could
  // shift the name/primary of a card that is already correct.
  if (hidden.length && !/https?:\/\//i.test(text)) text = text.trimEnd() + "\n" + hidden.join("\n");
  if (!OPPO_GATE.test(text)) { LAST_GATE = "keyword"; return null; }
  if (looksLikeDigest(text)) { LAST_GATE = "digest"; return null; }
  // Group chat is not an opportunity — check the SHAPE of the message, not keywords.
  if (looksLikeChat(text)) { LAST_GATE = "chat"; return null; }
  const first = firstUrl(text);
  if (!first) { LAST_GATE = "nohttp"; return null; }
  const links = extractLinks(text);
  // P0 (9 Dec): ALL links point at articles/blogs = news, not an actionable job.
  // Measured: card "Komisi Eropa" from channel-aer.example/id/blogs/...
  // Exception: CAMPAIGN blogs ("/blog/campaigns/...") are still action pages —
  // measured false positive "#74 Trustwallet Gacha". An action word in the path = not news.
  // Tested on the PATH only: the host "channel-aer.example" contains the word "airdrop" and
  // used to disable this gate for every link on that host.
  const ARTICLE = /\/(blog|blogs|news|articles?|posts?)\//i;
  const ACTION_IN_PATH = /(campaign|quest|claim|airdrop|mint|register|waitlist|launch|event|giveaway)/i;
  const pathOf = (u: string): string => { try { return new URL(u).pathname; } catch { return ""; } };
  if (links.length && links.every((u) => ARTICLE.test(pathOf(u)) && !ACTION_IN_PATH.test(pathOf(u)))) {
    LAST_GATE = "news"; return null;
  }
  // Hard block for Galxe projects (project links galxe.com/p7987ff.example/galaxy.eco).
  if (links.some(isDeniedHost)) { LAST_GATE = "denyhost"; return null; }
  // The first link is often not a project page: a social channel (t.me / x.com / youtube)
  // or infra (bridge/faucet/explorer). Social cases used to `return null` immediately
  // → the card was lost entirely; infra cases only produced a nonsense project name. Now
  // both are skipped: use the first link that really is a project page.
  // AUDIT F1 (30 Nov): app store / form / docs / marketplace = PLATFORM, not a
  // project. "play.google.com" used to be used as the name → a card named "Google".
  const SOCIAL = /t\.me\/|telegram\.me\/|x\.com\/|twitter\.com\/|youtu/i;
  const PLATFORM = /play\.google\.com|apps\.apple\.com|docs\.google\.com|forms\.(gle|office)|drive\.google\.com|zohopublic|surveymonkey|typeform|notion\.(so|site)|gitbook\.io|medium\.com|substack\.com|linktr\.ee|opensea\.io|magiceden\.io|galxe\.com|zealy\.io|layer3\.xyz|taskonx\.xyz|questn\.com|gleam\.io|airdrop\.io|docs\.[a-z0-9-]+\./i;
  const unusable = (u: string) => SOCIAL.test(u) || PLATFORM.test(u) || isInfraUrl(u) || isMarketLink(u);
  const firstUsable = unusable(first) ? links.find((u) => u && !unusable(u)) : first;
  // AUDIT F1: if ALL links are platform/social but the TEXT names the project clearly
  // ("Bitget Exchange survey", "Update Vicehood"), the card is still created with the
  // platform link as is — a card with a secondary link beats losing a real
  // opportunity entirely. The name still must come from the text, not the host.
  if (!firstUsable) {
    // PORT V1: quest-platform links (galxe/zealy/layer3/questn/taskonx) carry the
    // project HANDLE in the path — that is the best name, more accurate than the text.
    const fromPlatform = links.map(nameFromQuestPlatform).find(Boolean) ?? "";
    // AUDIT 1 Dec: the Telegram mini-app handle is also a legitimate name source in this branch.
    // The message "$LABR ... Register: t.me/LabradorHashBot/app?startapp=..." only
    // has a project marker in the bot handle; without this the whole card is lost.
    const fromTgApp = links.map(nameFromTelegramApp).find(Boolean) ?? "";
    const fromText = fromPlatform || fromTgApp || projectNameFromText(text) || nameFromTextFallback(text);
    if (!fromText) { LAST_GATE = "name"; return null; }
    // AUDIT F1d (30 Nov): this branch used to LOCK tier "B" and bypass
    // buzzTier entirely, so a card whose links are all platform/social
    // could never rise to A — its notification vanished with no error. Measured:
    // 7 cards (Tap Tap, Site 28, Site-k Still, Site-c x3, Land) had buzz A
    // but were stored as B. Buzz still only RAISES, just like the normal path.
    const buzzPlat = buzzTier(fromText, archive);
    const tierPlat: "S" | "A" | "B" | "C" = buzzPlat === "S" || buzzPlat === "A" ? buzzPlat : "B";
    return { name: fromText.slice(0, 80), link: first, links, tier: tierPlat, quest_type: guessQuestType(text) };
  }
  const link = firstUsable;
  let name = projectNameFromText(text);
  // V1 order: text first, host later. The host is only the last net — names
  // from the host are often wrong ("Romeprotocol" for the project "Rome"/"Ostia").
  if (!name) name = nameFromTextFallback(text);
  // PORT V1 (30 Nov): platform handle first, then host. The host is only the last net.
  if (!name) name = nameFromQuestPlatform(link);
  // NOTE (1 Dec): nameFromTelegramApp is NOT used on this path. A real project
  // link already exists here, and its host always yields a name — so
  // putting the bot handle here never proved to change anything (a mutant
  // that deletes it passed the tests). A rule that cannot be proven is not
  // installed; the bot handle is only used in the "all links platform/social" branch
  // below, where it is the only marker.
  if (!name) name = ecoNameFromUrl(link, nameFromTextFallback(text));
  if (!name) name = nameFromTextFallback(text);
  if (!name) { LAST_GATE = "name"; return null; }
  // Final AUDIT F1 guard: a name made only of a ref code / hash / TLD is not a card.
  const refs = refCodesOf(text);
  if (isJunkName(name, refs)) { LAST_GATE = "name"; return null; }
  // A name whose EVERY word is generic ("Airdrops", "New Airdrops") is not an identity.
  // AUDIT 1 Dec (measured): this rule also dropped REAL names that happen to be
  // made of common words — "DROP KITTY" (site-11.example) was lost entirely because
  // "code" and "kitty" are both in GENERIC_WORDS. The distinguisher is structural
  // evidence: if the project page host contains that name without separators
  // (site-11.example ⊃ "dropkitty"), the name is real. Without that evidence, reject.
  const nw = name.toLowerCase().split(/\s+/).filter(Boolean);
  if (nw.length && nw.every((w) => GENERIC_WORDS.has(w) || NAME_DENY.has(w.toUpperCase()) || TLD_DENY.has(w))) {
    const flatName = nw.join("");
    let host = "";
    try {
      host = new URL(link).hostname.toLowerCase().replace(/^www\./, "").replace(/[^a-z0-9]/g, "");
    } catch {
      host = "";
    }
    if (!host || !host.includes(flatName)) { LAST_GATE = "name"; return null; }
  }
  const base: "S" | "A" | "B" | "C" = "B";
  const buzz = buzzTier(name, archive);
  const tier = buzz === "S" || buzz === "A" ? buzz : base; // buzz only raises
  return { name: name.slice(0, 80), link, links, tier, quest_type: guessQuestType(text) };
}
