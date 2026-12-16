// Screening heuristik — port dari v1 (komit e21fa0a/e38a7ed), nol LLM (K2).
// Sumber rujukan: the v1 tracker/src/lib/news.ts + types.ts

export const OPPO_GATE =
  /airdrop|new airdrops|airdrops|new testnet|testnet|quest|nft|bug ?hunt(?:ing|er)s?|points?|faucet|farming|incentive|campaign|early ?access|whitelist|waitlist|mainnet|tge|presale|interaction|task|agentic|mint|\.ai\b/i;

export const GENERIC_WORDS = new Set([
  "airdrop", "airdrops", "blockchain", "chain", "network", "protocol", "foundation", "finance",
  "official", "testnet", "mainnet", "quest", "labs", "lab", "dao", "the", "and",
  "app", "new", "token", "coin", "crypto", "quantum", "exchange", "model", "action",
  // jargon grup airdrop — kalau ikut jadi token buzz, tier naik palsu ("Spherz GTD" -> S)
  "gtd", "wl", "fcfs", "nft", "mint", "season", "drop", "free", "claim", "reward",
  "rewards", "points", "task", "tasks", "waitlist", "whitelist", "presale", "tge",
  "og", "alpha", "spot", "allocation", "snapshot", "listing", "launch", "live",
  "farm", "farming", "eligible", "eligibility", "galxe", "zealy", "layer3", "campaign",
  "beta", "giveaway", "hold", "phase", "price", "round", "sale", "stake", "staking",
  // AUDIT F1 (30 Nov) — kata Indonesia/Inggris UMUM yang lolos jadi token buzz.
  // Terukur: "kalian", "untuk", "masih", "belum", "bisa", "jangan", "lagi",
  // "semua" semuanya mendapat tier A karena kata-kata ini muncul di ratusan
  // pesan obrolan. Tier A memicu notifikasi, jadi ini bukan cacat kosmetik.
  "kalian", "untuk", "masih", "belum", "sudah", "bisa", "jangan", "lagi", "semua",
  // AUDIT F1b (30 Nov): kata kerja/sapaan obrolan Indonesia yang muncul di AWAL
  // baris lalu diambil jadi nama kartu. Terukur: "Garap ini Rame + Gratis" ->
  // kartu "Garap" tier A (notif!), "Gasiin ini bang" -> "Gasiin", "Modal $35 an
  // klo engk ada hradware" -> "Modal". 14 kartu sah di uji yang sama (ZENTRA,
  // Site 28, Rally, Ascenta, Vantis, SafePal, Ankou, Freemilk, RGBStone) TIDAK
  // terpengaruh — kata-kata ini tidak pernah jadi nama proyek.
  "garap", "gasiin", "gasin", "gas", "coba", "ikut", "buruan", "kejar", "modal",
  "rame", "ramai", "mantap", "gasken", "gaskeun", "otw", "udah", "udh", "aja", "saja",
  "bang", "mas", "bro", "kak", "min", "nih", "sih", "deh", "dong", "ya", "yah",
  "tambah", "level", "point", "buat", "cara", "gratis", "gampang", "mudah", "hasil",
  "main", "jalan", "punya", "mimin", "baru", "your", "instant", "trade",
  // AUDIT F1g (30 Nov): nama CHAIN bukan nama proyek. Terukur di DB: kartu
  // #146 bernama "BASE" (isi: "Finally akhirnya $BASE TGE 2666") dan #170
  // "TON" (isi: "TON FISH Airdrop"). Chain disebut di hampir setiap pesan
  // airdrop, jadi token ini juga memberi buzz palsu: "BASE" dapat tier A dari
  // 14 pesan yang menyebut chain, bukan proyeknya. Nama proyek tidak pernah
  // HANYA nama chain — proyek di atas chain memakai namanya sendiri.
  // "sol"/"sui"/"sei" sengaja TIDAK dimasukkan: terlalu pendek, sering jadi
  // potongan kata lain (sole/suitable) dan belum terukur sebagai kartu.
  "base", "solana", "ethereum", "polygon", "arbitrum", "optimism", "avalanche",
  "tron", "monad", "berachain", "linea", "scroll", "zksync", "starknet",
  "hyperliquid", "plasma", "unichain", "bnb", "bsc", "ton",
  "pool", "market", "lancar", "checkpoint", "code", "kitty", "yang",
  "dengan", "dari", "pada", "akan", "ini", "itu", "juga", "saja", "aja", "banyak",
  "sedikit", "besar", "kecil", "tinggi", "rendah", "cepat", "lama", "sekarang",
  // AUDIT 30 Nov (lanjutan): kata kerja perintah + satuan waktu yang muncul di
  // AWAL baris pengumuman. Terukur setelah fix `$TICKER`: "Lanjut lagi bang
  // Site 28" -> kartu "Lanjut", "Untuk kalian yg garap kukdooo" -> "Untuk",
  // "Update Saturn ... 23:59 UTC" -> "UTC". Semua ini kata fungsi, bukan nama.
  "lanjut", "lanjutan", "update", "terbaru", "segera", "nanti", "besok", "kemarin",
  "utc", "wib", "gmt", "est", "pst", "am", "pm", "jam", "menit", "detik", "hari",
  "tanggal", "minggu", "bulan", "tahun", "deadline", "batas", "waktu", "sisa",
  "reminder", "peringatan", "penting", "catatan", "note", "info", "kabar", "berita",
  // AUDIT F1d (30 Nov): kata sambung/keterangan Indonesia + kata Inggris umum
  // yang jadi NAMA KARTU setelah aturan dedup diperbaiki. Terukur dari 50 kartu
  // yang terbuka: "Kalo" (tier A!), "Mungkin", "Konteks", "Apdate" (typo
  // "update"), "EARNED", "Reminder", "Win", "Old". Semua ini bukan proyek.
  "kalo", "kalau", "mungkin", "konteks", "apdate", "earned", "reminder", "win",
  "old", "update", "telegram", "pancake", "thinking", "thinkers", "sweep",
  "levelup", "supermassive", "siteg", "nagbu", "mungkin", "kayak", "kaya",
  "emang", "memang", "gimana", "bagaimana", "kenapa", "soal", "tentang", "users", "user",
  // AUDIT F1e (30 Nov) — ditemukan saat MENAMPILKAN funnel, bukan saat audit:
  // "Kode viral terbaru😂 https://site-01.example/..." → kartu bernama
  // "Kode" (SITE-A yang benar cuma muncul sebagai link). "code" sudah ada di
  // daftar ini sejak awal; "kode" ejaan Indonesianya terlewat.
  // "OPEN HYPE https://site-23.example/..." → kartu "HYPE" karena "OPEN" ada di
  // NAME_DENY (kata perintah) dan "HYPE" lolos; nama proyeknya OpenHype.
  // Setelah keduanya generik, nama jatuh ke host → "Site-a" / "Site 21", benar.
  "kode", "hype",
]);

const NAME_DENY = new Set([
  "NEW", "LIVE", "TESTNET", "MAINNET", "DEVNET", "AIRDROP", "QUEST", "SEASON", "REWARD", "REWARDS",
  "FAUCET", "WHITELIST", "WAITLIST", "UPDATE", "ALERT", "INFO", "GUIDE", "TASK", "TASKS", "EVM", "NFT",
  "WL", "TGE", "AMA", "CLAIM", "POINTS", "CAMPAIGN", "MINI", "APP", "WEB", "DAPP", "SEPOLIA", "HOLESKY",
  "GOERLI", "AMOY", "ALWAYS", "NEVER", "USE", "WALLET", "HOLD", "BUY", "JOIN", "STAKE", "BRIDGE", "SOURCE",
  "NOTE", "STEP", "TOTAL", "SUPPLY", "MAX", "MIN", "ETH", "BNB", "SOL", "USDT", "USDC", "BTC", "API", "RPC",
  // AUDIT F1 30 Nov — kata yang lolos jadi NAMA KARTU di data nyata:
  // "URL" (Ostia/Rome), "FCFS" (Site 24), "USD" (Jumper), "COM" (Bitget survey).
  // Semua ini penanda format/istilah grup, bukan identitas proyek.
  "URL", "URI", "LINK", "HERE", "CLICK", "CHECK", "FCFS", "GTD", "OG", "USD", "EUR", "IDR",
  "COM", "NET", "ORG", "IO", "XYZ", "FUN", "AI", "BETA", "ALPHA", "DROP", "FREE", "REF", "CODE",
  "CHAIN", "NETWORK", "PROTOCOL", "FINANCE", "LABS", "DAO", "EXCHANGE", "TOKEN", "COIN",
  // AUDIT F1 lanjutan — kata perintah pembuka ikut jadi nama kartu:
  // "Register Site-d Waitlist" -> "Register Site-d", "Update Site-e" -> "Site-e Flash".
  "REGISTER", "UPDATE", "JOIN", "SUBMIT", "SIGN", "CONNECT", "FOLLOW", "SHARE", "DOWNLOAD",
  "START", "PLAY", "ENTER", "GET", "OPEN", "ADD", "TRY", "READ", "MORE", "DETAIL", "DETAILS",
  // bentuk jamak/varian yang lolos dari GENERIC_WORDS → kartu bernama "Airdrops"
  "AIRDROP", "AIRDROPS", "NEWS", "ALERT", "INFO", "LIST", "UPDATE", "REPORT", "THREAD",
  // AUDIT F1 — label host teknis yang lolos jadi nama kartu di data nyata:
  // "forms.gle" -> "Forms", "site-03.example" -> "Api".
  "FORMS", "API", "WWW", "MAIL", "BLOG", "SHOP", "STORE", "HELP", "SUPPORT", "ADMIN",
  // kata Indonesia generik yang ikut jadi nama ("Misi seru Airdrop INSTAN" -> "Misi")
  "MISI", "SERU", "INSTAN", "GRATIS", "DAFTAR", "BURUAN", "SEGERA", "CEK", "COBA",
  // AUDIT F1 — kata ganti/kata sambung Indonesia yang jadi nama kartu saat teks
  // obrolan grup lolos gate: "Kalian masih pada garap Zulti gak bro" -> "Kalian".
  "KALIAN", "UNTUK", "YANG", "DENGAN", "DARI", "PADA", "AKAN", "SUDAH", "BELUM", "BISA",
  "JANGAN", "LAGI", "SAJA", "AJAH", "AJAR", "BRO", "BANG", "MAS", "KAK", "GAN", "MIN",
  "INI", "ITU", "SEMUA", "TAMBAH", "LEVEL", "POINT", "POINTS", "JAM", "HARI", "KALI",
  // AUDIT 30 Nov: "Masih jauh bang token $BASE Jesse belom puas" -> kartu "Masih".
  "MASIH", "JAUH", "BELOM", "BELUM", "KATANYA", "PUAS", "JESSE",
]);

/** TLD & label host yang TIDAK PERNAH jadi nama proyek. */
const TLD_DENY = new Set([
  "com", "net", "org", "io", "xyz", "fun", "ai", "app", "dev", "co", "id", "me", "gg", "so",
  // AUDIT F1 (30 Nov): TLD 4+ huruf LOLOS filter `length >= 4` di buzzTier dan
  // filter `isTicker` di nameTokens, jadi kartu bernama "Online"/"Site" bisa
  // dapat buzz dari setiap domain .online/.site di arsip. Lengkapi daftarnya.
  // AUDIT F1b: "make" DULU saya masukkan ke GENERIC_WORDS (kata kerja Inggris
  // umum) dan itu REGRESI — make.fun adalah proyek nyata, dan label host
  // "make" dibunuh oleh daftar ini sehingga ecoNameFromUrl("make.fun") = "".
  // Kata kerja Inggris TIDAK boleh masuk daftar ini; yang perlu ditahan adalah
  // kata yang muncul sebagai NAMA KARTU, bukan kata di dalam domain.
  "info", "online", "site", "tech", "link", "space", "store", "website", "blog",
  "page", "cloud", "host", "domain", "email", "live", "world", "today", "zone",
  // label platform/suffix yang sering muncul sebagai host, bukan proyek
  "finance", "network", "protocol", "labs", "exchange",
  // AUDIT F1: "forms.gle" -> kartu "Forms"; "api." -> kartu "Api".
  "gle", "forms", "api", "www", "mail", "blog", "shop", "store", "help", "support",
  // P1 screener (9 Des): kata ganti yang BELUM ada di GENERIC_WORDS. Terukur:
  // kartu live "#134 Land" (tier A). "kalian/untuk/garap/..." sudah ditahan
  // GENERIC_WORDS sejak AUDIT F1 — tidak diulang di sini.
  "aku", "saya", "kita", "kamu", "gue", "gw", "lu", "lo", "yg", "jadi", "terus",
  "trus", "nah", "oh", "eh", "wah", "loh", "kok", "tapi", "land", "orang", "grup",
  "end", "transfer",
]);

export function firstUrl(text: string): string {
  return text.match(/https?:\/\/[^\s<"')\]]+/)?.[0]?.replace(/[.,)]+$/, "") ?? "";
}

export function extractLinks(text: string): string[] {
  // AUDIT 3 Des: dulu split per spasi + tuntut token DIAWALI http. URL yang
  // menempel emoji ("➡️https://testnet.litva.example") hilang total — kartu Litva
  // akhirnya cuma menyimpan link docs. Regex mencari URL di MANA PUN dalam teks.
  const out: string[] = [];
  for (const m of (text ?? "").matchAll(/https?:\/\/[^\s<>"')\]]+/gi)) {
    let u = m[0];
    while (u && ".,;:!?)]}".includes(u[u.length - 1])) u = u.slice(0, -1);
    if (u && !out.includes(u)) out.push(u);
  }
  return out;
}

/** Link pilihan (proyek) selalu di urutan pertama; sisanya menyusul tanpa duplikat.
 *  Kartu menyimpan hasil ini, dan UI/validator/builder membaca links[0]. */
export function primaryFirst(link: string, links: string[]): string[] {
  // Dedup SEMUA (bukan cuma vs primary). Audit 3 Des: versi pertama menyisakan
  // duplikat di ekor saat backfill union(cur, baru) — #191 dapat docs 2x.
  const seen = new Set<string>();
  const out: string[] = [];
  for (const u of [link, ...(links ?? [])]) {
    if (!u || seen.has(u)) continue;
    seen.add(u);
    out.push(u);
  }
  return out;
}

/** URL infrastruktur (bridge/faucet/explorer/sosial) — bukan identitas proyek. */
export function isInfraUrl(u: string): boolean {
  let host = "";
  try {
    host = new URL(u).hostname.toLowerCase();
  } catch {
    return true;
  }
  if (/(^|[.\-])(bridge|faucet|explorer|scan|rpc|docs?|dispensary)([.\-]|$)/.test(host)) return true;
  // Root domain: "co.uk"/"com.br"/"pdf92f5.example" bikin slice(-2,-1) salah → infra URL lolos jadi identitas proyek.
  const parts = host.split(".");
  const twoPart = new Set(["co", "com", "net", "org", "ac", "gov", "or", "ne"]);
  const root = parts.length >= 3 && twoPart.has(parts[parts.length - 2])
    ? parts[parts.length - 3] ?? ""
    : parts[parts.length - 2] ?? "";
  // AUDIT F1c: tool generik (checker/incinerator/revoke) BUKAN situs proyek —
  // "Check Emlig bang" + sol-incinerator.com/airdrop-checker dulu jadi kartu
  // "Emlig". Tool semacam ini dipakai untuk MEMERIKSA proyek lain.
  if (/^(sol-incinerator|incinerator|airdrop-checker|wallet-checker|revoke|debank|zapper|tokensniffer|honeypot)$/.test(root)) return true;
  if (/(^|[.\-])(checker|incinerator|revoke)([.\-]|$)/.test(host)) return true;
  return /^(x|twitter|t|telegram|discord|github|medium|mirror|youtu|youtube|opensea|galxe|zealy|layer3|questn|linktr|notion|gitbook|reddit|instagram)$/.test(root);
}

/** PORT V1 parse.ts: link quest platform membawa HANDLE proyek di path.
 *  galxe.com/site-i/campaign/x → "site-i", bukan "Galxe".
 *  V2 dulu cuma punya daftar PLATFORM (buang link), jadi peluang yang
 *  seluruhnya di galxe/zealy hilang atau jatuh ke nama host. */
const PLATFORM_PATTERNS: Array<{ re: RegExp; nameFrom: (m: RegExpMatchArray) => string }> = [
  { re: /(?:galxe\.com|galaxy\.eco)\/quest\/([A-Za-z0-9_-]{3,})/, nameFrom: (m) => m[1] },
  { re: /(?:galxe\.com|galaxy\.eco)\/([A-Za-z0-9_-]{3,})/, nameFrom: (m) => m[1] },
  // Zealy punya DUA bentuk: /c/<komunitas> dan /cw/<komunitas> (yang kedua yang
  // dipakai di tautan nyata — zealy.io/cw/mexc/questboard). Pola lama cuma
  // menangkap /c/, jadi kartu "Zealy x MEXC" jatuh ke null.
  { re: /(?:zealy\.io|crew3\.xyz)\/c(?:w)?\/([A-Za-z0-9_-]+)/, nameFrom: (m) => m[1] },
  // AUDIT 30 Nov: pola lama mengambil SEGMEN PERTAMA apa pun, jadi
  // layer3.xyz/quests/site-i -> "Quests" dan taskonx.example/quest/734227935 ->
  // angka. Path platform punya segmen tetap (quests/quest/campaign) yang harus
  // dilewati; handle proyek ada SETELAHNYA, atau segmen pertama kalau bukan
  // segmen tetap.
  { re: /layer3\.xyz\/(?:quests?|campaigns?|c)\/([A-Za-z0-9_-]{3,})/, nameFrom: (m) => m[1] },
  { re: /layer3\.xyz\/([A-Za-z0-9_-]{3,})\/(?:quests?|campaigns?)/, nameFrom: (m) => m[1] },
  { re: /questn\.com\/(?:q|quest|quests|campaigns?)\/([A-Za-z0-9_-]{3,})/, nameFrom: (m) => m[1] },
  { re: /taskonx\.xyz\/(?:quest|quests|campaigns?|en\/quest)\/([A-Za-z0-9_-]{3,})/, nameFrom: (m) => m[1] },
];

/** Handle proyek dari link quest platform, atau "" kalau bukan platform. */
export function nameFromQuestPlatform(url: string): string {
  for (const p of PLATFORM_PATTERNS) {
    const m = url.match(p.re);
    if (m) {
      const handle = p.nameFrom(m);
      // handle generik ("c", "campaign", "quest") bukan nama proyek; ID numerik
      // (taskonx.example/quest/734227935) juga bukan — itu nomor quest, bukan proyek.
      const numeric = /^\d+$/.test(handle);
      if (handle && handle.length >= 3 && !numeric && !GENERIC_WORDS.has(handle.toLowerCase())) {
        return handle.replace(/[-_]+/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
      }
    }
  }
  return "";
}

/** PORT V1 parse.ts ecoNameFromUrl: nama ekosistem dari host, sadar nama induk.
 *  site-32.example → "Site 10" (bukan "Swap"); site-12.example dengan
 *  induk "Site 10" → "Signal". Label aksi cuma dipakai kalau tak ada kandidat. */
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

/** Ref/affiliate code di query param — bukan nama proyek.
 *  "site-25.example/earn?ref=AA6F0B3E" dulu jadi kartu "AA6F0B3E". */
export function refCodesOf(text: string): Set<string> {
  const out = new Set<string>();
  for (const m of (text ?? "").matchAll(/[?&](?:ref|referral|code|invite|aff|r)=([A-Za-z0-9_-]{3,32})/g)) {
    out.add(m[1].toLowerCase());
  }
  return out;
}

/** Nama proyek dari teks: token KAPITAL diikuti kata kunci proyek dalam 40 char. */
export function projectNameFromText(text: string): string {
  const head = (text ?? "").replace(/\s+/g, " ").slice(0, 200);
  const refs = refCodesOf(text);
  const re = /\b([A-Z][A-Z0-9]{2,15})\b/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(head))) {
    const tok = m[1];
    if (NAME_DENY.has(tok)) continue;
    // AUDIT F1d (30 Nov): jalur token KAPITAL dulu TIDAK memeriksa
    // GENERIC_WORDS — hanya NAME_DENY. Akibatnya kata umum yang kebetulan
    // ditulis kapital ("EARNED", "USERS", "WIN") lolos jadi NAMA KARTU walau
    // sudah ada di daftar kata generik. Dua daftar yang seharusnya sepakat.
    if (GENERIC_WORDS.has(tok.toLowerCase())) continue;
    // AUDIT 30 Nov: token KAPITAL satu kata yang cuma kata fungsi Indonesia
    // tetap lolos lewat jalur ini walau sudah ada di GENERIC_WORDS — karena
    // daftar itu diperiksa dengan `tok.toLowerCase()` sementara `NAME_DENY`
    // memakai huruf besar. "Untuk kalian yg garap kukdooo" -> kartu "Untuk".
    // Periksa ulang tanpa bergantung pada besar-kecil huruf.
    if (GENERIC_WORDS.has(tok.toLowerCase().trim())) continue;
    if (/^\d+$/.test(tok)) continue;
    // AUDIT F1: referral/affiliate code bukan nama proyek. "site-25.example/earn?ref=AA6F0B3E"
    // dulu jadi kartu "AA6F0B3E" padahal proyeknya SITE-B (ada di baris pertama).
    if (refs.has(tok.toLowerCase())) continue;
    // AUDIT F1: hash/ref code (AA6F0B3E) bukan nama proyek — 6+ char campur
    // angka & huruf tanpa vokal. Dulu lolos jadi kartu "AA6F0B3E".
    if (/^[0-9A-F]{6,}$/.test(tok) && !/[AEIOUY]/.test(tok.slice(0, 4))) continue;
    const after = head.slice(m.index + tok.length, m.index + tok.length + 40).toLowerCase();
    if (/testnet|mainnet|devnet|airdrop|season|quest|point|campaign|launch|live|whitelist|waitlist|presale|tge/.test(after)) {
      // AUDIT 30 Nov: token yang ditulis `$TICKER` adalah TICKER TOKEN, bukan
      // nama proyek. "Site 28 giving away $10,000 in $BONK" dulu jadi kartu
      // "BONK" padahal proyeknya Site 28. Terukur 20 kartu bernama ticker.
      // Nama proyek tidak pernah ditulis dengan awalan dolar.
      if (head[m.index - 1] === "$") continue;
      return tok;
    }
  }
  return "";
}

export const QUEST_TYPES = ["testnet", "mainnet", "quest", "node", "nft", "waitlist", "bounty", "social", "bot", "other"] as const;

/* Jenis garapan dari teks — PORT V1 news.ts:guessQuestType (30 Nov).
 * Urutan = presedensi, bukan selera: sinyal paling SPESIFIK dulu, sinyal
 * paling lemah (social) paling akhir. V2 sebelumnya menaruh `waitlist` di
 * depan dan `social` sebelum `quest`, plus memakai kata TELANJANG
 * (`telegram`, `like`, `join`, `bot`, `task`) — terukur 70/165 kartu (42,4%)
 * salah kategori: "Join telegram" jadi social, quest berubah jadi social.
 * Kata sosial sekarang HARUS berbatas kata dan tidak boleh cuma menyebut
 * platform. */
export function guessQuestType(text: string): string {
  const t = text.toLowerCase();
  if (/\bnode\b|\bvalidator\b/.test(t)) return "node";
  if (/testnet|devnet|faucet|sepolia|base sep|holesky|amoy/.test(t)) return "testnet";
  if (/mainnet/.test(t)) return "mainnet";
  // Bug bounty — sinyal paling spesifik (platform + frasa), sebelum label apa pun.
  // Tanpa ini, 67 kartu `other` menampung semua bounty (12 Des).
  if (/immunefi|sherlock|cantina|hackenproof|code4rena|bug ?bounty|bug-bounty|hackathon/.test(t)) return "bounty";
  // LABEL PEMBUKA menang atas metadata acara. Template agregator selalu
  // menaruh label di awal: "New Waitlist: X ➖ Complete All Task ➖ Submit EVM
  // Address ➖ Supply : 3,000 ➖ Mint Price : Free ➖ Mint Date : TBA". Tanpa
  // aturan ini, kata generik `mint`/`supply` di ekor membuat blok nft menang —
  // terukur 6 kartu `new` jadi `nft` sementara 13 kartu bersaudara (template
  // IDENTIK) tersimpan `waitlist`. Inkonsisten pada teks yang sama = cacat.
  // Sempit: hanya AWALAN. "waitlist" di tengah teks = langkah di dalam alur
  // lain (#22 Site-h "New Whitelist: … click on waitlist" = whitelist NFT)
  // atau cuma kabar (#108 "86 moved up from the waitlist" = checker).
  const lead = t.replace(/^[\s\[(]*/, "").replace(/^(new|update|hot|breaking)[\s:!-]+/, "");
  if (/^waitlist\b/.test(lead)) return "waitlist";
  if (/^whitelist\b/.test(lead)) return "nft";
  // WL/mint NFT bertebaran — cek sebelum quest/waitlist biar "whitelist mission" gak nyasar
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

/** Token yang TIDAK membuktikan dua kartu satu proyek.
 *  AUDIT F1d (30 Nov): jalur overlap-token di sameProjectName memakai SEMUA
 *  token nama, termasuk kata yang mendeskripsikan BENTUK acara, bukan
 *  identitasnya. Terukur di data nyata: "Site-g Checker" vs "Site 18
 *  Checker" dianggap satu proyek karena sama-sama punya token "checker" —
 *  dan karena dedup poll berjalan atas kartu yang sudah ada, kartu KEDUA
 *  dibuang tanpa jejak. Lima kartu nyata hilang begini (Checker x3,
 *  Survey x2). Overlap hanya sah kalau tokennya khas. */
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
  // AUDIT 1 Des (terukur): kata BENDA UMUM di dunia kripto bukan bukti dedup.
  // "LF Wallet" vs "Site-f" dianggap satu proyek karena token "wallet" termuat
  // di "site-f" — dua proyek berbeda, kartu kedua dibuang tanpa jejak.
  "wallet", "wallets", "exchange", "dex", "swap", "bridge", "games", "game",
  "hub", "club", "zone", "space", "world", "app", "dapp", "market", "markets",
]);

/** Sama proyek: containment dua arah; nama <4 char = exact match doang (pelajaran "MCP").
 *  Plus overlap token khas (pelajaran grouping S6 v1: "Glyph FCFS" vs "Glyph Early
 *  Access" nggak saling containment tapi satu proyek — token "glyph" bersama).
 *  AUDIT F1d: token pembentuk-acara (DEDUP_STOP) TIDAK boleh dijadikan bukti. */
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

/** Host kanal/infra — bukan identitas proyek, jangan dipakai untuk dedup. */
const HOST_INFRA = new Set([
  "x.com", "twitter.com", "t.me", "telegram.me", "discord.com", "discord.gg", "youtube.com", "youtu.be",
  "github.com", "medium.com", "mirror.xyz", "opensea.io", "galxe.com", "zealy.io", "layer3.xyz",
  "linktr.ee", "notion.so", "gitbook.io", "reddit.com", "instagram.com", "play.google.com",
  "docs.google.com", "forms.gle", "drive.google.com", "zohopublic.com.cn", "taskonx.example",
]);

/** Host proyek dari URL — dipakai dedup supaya dua kartu beda-nama tapi satu
 *  situs (ATLAS vs Site 14, TRAC vs TNK vs TAP di faucet.trac.network)
 *  tidak lolos jadi kartu ganda. AUDIT F1: dulu dedup cuma nama → 16 host
 *  punya >1 kartu. */
export function projectHost(url: string): string {
  try {
    const h = new URL(url).hostname.toLowerCase().replace(/^www\./, "");
    if (HOST_INFRA.has(h)) return "";
    // AUDIT F1d (30 Nov): faucet/bridge/explorer/scan/rpc = INFRASTRUKTUR, bukan
    // identitas proyek — dan dulu di-strip prefix lalu root-nya dipakai, jadi
    // faucet.giva.example menjadi "site-14.example" dan DUA PROYEK BERBEDA yang memakai
    // faucet jaringan yang sama dianggap satu. Terukur: kartu "Site-b" dibuang
    // karena "Site-c" sudah punya faucet.giva.example. Membuang dedup ini memang
    // membuat TRAC/TNK/TAP muncul sebagai tiga kartu (mereka berbagi
    // faucet.trac.network) — itu duplikat KOSMETIK yang bisa di-merge manual,
    // jauh lebih murah daripada menghilangkan proyek nyata tanpa jejak.
    if (/^(faucet|bridge|explorer|scan|rpc|dispensary|swap)\./.test(h)) return "";
    // testnet./app./portal. = subdomain fungsi dari proyek yang SAMA
    return h.replace(/^(testnet|app|portal|earn|airdrop|task|quest)\./, "");
  } catch {
    return "";
  }
}

/** Root dari host INFRASTRUKTUR (faucet./bridge./explorer./scan./rpc.).
 *  AUDIT F1d (30 Nov): sinyal ini LEMAH. Dua proyek berbeda sering memakai
 *  faucet jaringan yang sama — terukur: "Site-c" (p202f09.example) dan "Site-b"
 *  (site-25.example) sama-sama menautkan faucet.giva.example, dan karena host di-strip
 *  jadi "site-14.example", kartu Site-b dibuang tanpa jejak. Tapi sinyal ini juga
 *  SATU-SATUNYA yang menyatukan TRAC/TNK/TAP (faucet.trac.network).
 *  Pembedanya: root faucet itu milik proyeknya sendiri atau tidak. Jadi host
 *  lemah hanya dipakai kalau root-nya muncul di nama salah satu kartu. */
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

/** Handle kanal AGREGATOR / exchange — bukan identitas proyek.
 *  Bukti terukur (diag internal tracker): handle ini muncul sebagai
 *  "Source:" di BANYAK kartu dengan nama proyek berbeda (aggairdrop1 9 pesan
 *  → Site 11, MBTC, SITE 9, Canton; bitget → Bitget, NVDA). Kalau handle
 *  ini dipakai sebagai bukti identitas, semua kartu dari kanal itu jadi satu. */
const SOCIAL_AGG = new Set([
  "aggairdrop1", "aggairdrop2", "aggairdrop5", "aggairdrop4", "aggairdrop6",
  "bitget", "binance", "okx", "bybit", "gate_io", "mexc", "kucoin", "coinbase",
  "airdrop", "airdrops", "crypto", "web3", "defi", "nft",
]);

/** Identitas SOSIAL dari sebuah URL — handle proyek di platform yang tidak
 *  membawa nama proyek di host.
 *  Akar masalah (30 Nov): `projectHost("https://x.com/voicecc/status/1")` = ""
 *  by design (x.com bukan identitas proyek), jadi dua kartu yang HANYA
 *  menautkan post X yang sama tidak pernah terlihat sebagai duplikat. Terukur:
 *  4 pasang duplikat hidup di DB (#68/#158 voicecc, #76/#132 SampleBot,
 *  #128/#150 saturn_credit, #135/#153 polyx_market).
 *  Aturan konservatif:
 *   - X/Twitter: handle = identitas (kecuali agregator di atas).
 *   - t.me: HANYA mini-app (`?startapp=`/`?start=`) yang jadi identitas. Post
 *     kanal `t.me/<kanal>/<id>` = kanal agregator → bukan identitas.
 *   - Platform lain: "" (host sudah ditangani projectHost). */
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
    // i/status, intent/..., home — bukan handle proyek
    if (!h || h === "i" || h === "intent" || h === "home" || h === "share") return "";
    if (SOCIAL_AGG.has(h)) return "";
    return `x:${h}`;
  }
  if (host === "t.me" || host === "telegram.me") {
    const h = seg(1);
    if (!h || SOCIAL_AGG.has(h)) return "";
    // mini-app = pintu masuk aplikasi proyek; post kanal = arsip agregator
    if (!/[?&]start(app)?=/.test(u.search)) return "";
    return `tg:${h}`;
  }
  return "";
}

/** Dedup gabungan: nama ATAU host proyek yang sama. */
export function sameProject(a: { name: string; links: string[] }, b: { name: string; links: string[] }): boolean {
  // AUDIT 1 Des (terukur): containment normName TANPA syarat panjang menyatukan
  // proyek BERBEDA — "Base" ⊂ "BasePaint" (bridge.base.org vs basepaint.xyz)
  // dan "FISH" ⊂ "Tonfish FEED" dianggap satu, jadi kartu kedua dibuang tanpa
  // jejak. Tapi containment juga satu-satunya yang menyatukan "SITE-J" ⊂
  // "Site 11". Pembedanya: bukti struktural. Jadi containment dengan sisi
  // pendek < 6 char hanya sah kalau HOST PROYEK-nya sama. Identitas sosial dan
  // token bersama TIDAK diulang di sini — keduanya sudah punya blok sendiri di
  // bawah, dan mengulangnya membuat baris ini tidak bisa diuji (mutan yang
  // menghapusnya lolos karena blok lain menutupi). Satu aturan, satu tempat.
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
  // Kartu "Site 11" vs "SITE-J First" tidak tertangkap containment nama
  // ("gama" < 4 char → aturan minimum panjang), tapi jelas satu proyek.
  // Bandingkan token nama yang saling termuat utuh (≥4 char) — bukan
  // substring bebas, supaya "Tap" tidak menempel ke "Site 31".
  //
  // AUDIT 30 Nov (temuan saat apply): token-prefix juga menempelkan proyek
  // BERBEDA yang kebetulan berbagi awalan — "Zero Guy" ⊂ "Zeroni" (pe31d81.example
  // vs zeroni.art). Aturan diperketat: token pendek (4–5 char) hanya boleh
  // cocok PERSIS, atau termuat sebagai AWALAN dari token lain yang panjangnya
  // ≥ token pendek + 3 ("gama"→"site-j" 5 vs 9 = ok; "zero"→"zeroni" 4 vs 6
  // = ditolak). Token ≥6 char tetap boleh saling termuat bebas.
  const ta = nameTokens(a.name).filter((t) => !DEDUP_STOP.has(t) && t.length >= 4);
  const tb = nameTokens(b.name).filter((t) => !DEDUP_STOP.has(t) && t.length >= 4);
  const tokenMatch = (x: string, y: string): boolean => {
    if (x === y) return true;
    const [short, long] = x.length <= y.length ? [x, y] : [y, x];
    // containment hanya sah kalau token pendeknya sendiri sudah khas (≥6 char):
    // "site-k" ⊂ "site-k" ya; "zero" ⊂ "zeroni" TIDAK (itu dua proyek).
    if (short.length >= 6 && long.includes(short)) return true;
    // awalan dengan selisih ≥3: "gama" → "site-j" ya; "zero" → "zeroni" tidak.
    return long.startsWith(short) && long.length - short.length >= 3;
  };
  if (ta.length && tb.length && ta.some((x) => tb.some((y) => tokenMatch(x, y)))) return true;
  const ha = new Set(a.links.map(projectHost).filter(Boolean));
  const hb = new Set(b.links.map(projectHost).filter(Boolean));
  for (const h of ha) if (hb.has(h)) return true;
  // Identitas sosial: dua kartu yang menautkan handle proyek yang SAMA
  // (x.com/<handle> atau mini-app t.me/<bot>?startapp=) = satu proyek walau
  // host-nya kosong. Agregator dikecualikan di socialIdentity().
  const sa = new Set(a.links.map(socialIdentity).filter(Boolean));
  const sb = new Set(b.links.map(socialIdentity).filter(Boolean));
  for (const s of sa) if (sb.has(s)) return true;
  // host infrastruktur = sinyal lemah: hanya sah kalau root-nya milik salah
  // satu proyek (root muncul di nama kartu).
  const wa = new Set(a.links.map(weakHost).filter(Boolean));
  const wb = new Set(b.links.map(weakHost).filter(Boolean));
  if (!wa.size && !wb.size) return false;
  const rootOf = (host: string) => host.split(".")[0] ?? "";
  // AUDIT F1d: aturan "faucet root sama + root muncul di nama" DIBUANG. Nama
  // proyek sering menyebut NAMA CHAIN, bukan kepemilikan faucet: "SITE-B GIVA"
  // memuat "giva" karena itu jaringan tempat ia berjalan, dan aturan itu
  // membuat Site-c & Site-b dianggap satu proyek padahal dua situs berbeda.
  // Yang tersisa cuma bukti struktural: satu sisi faucet, sisi lain host
  // proyek dengan root yang sama (TRAC: faucet.trac.network vs trac.network).
  for (const h of wa) if ([...hb].some((x) => rootOf(x) === h)) return true;
  for (const h of wb) if ([...ha].some((x) => rootOf(x) === h)) return true;
  return false;
}

/** Token penanda nama — buzz pakai ini; jargon grup dibuang GENERIC_WORDS. */
export function nameTokens(name: string): string[] {
  const out = new Set<string>();
  // isi kurung = alias/ticker, hampir selalu penanda kuat: (Dachain), (DAC)
  for (const paren of name.matchAll(/\(([^()]+)\)/g)) {
    for (const w of paren[1].match(/[A-Za-z0-9]+/g) ?? []) {
      const lw = w.toLowerCase();
      if (lw.length >= 2 && !GENERIC_WORDS.has(lw)) out.add(lw);
    }
  }
  // PORT V1 (30 Nov): kata biasa — kapital semua (ticker, mis. "DAC Quantum")
  // lolos walau pendek; kata normal harus >= 4 huruf dan bukan kata generik.
  // CATATAN JUJUR: V1 pun meloloskan "COM" (isTicker menerima 2-6 char kapital),
  // jadi lubang TLD ini WARISAN, bukan regresi murni. Yang menutupnya = TLD_DENY
  // di bawah (tambahan V2). Tanpa itu \bcom\b cocok dengan SETIAP domain .com
  // di arsip → kartu "Com" dapat tier S tanpa satu pun orang menyebut proyeknya.
  const stripped = name.replace(/\([^()]*\)/g, " ");
  for (const w of stripped.match(/[A-Za-z0-9]+/g) ?? []) {
    const lw = w.toLowerCase();
    if (GENERIC_WORDS.has(lw)) continue;
    if (TLD_DENY.has(lw)) continue; // TLD/label host bukan penanda proyek
    const isTicker = /^[A-Z0-9]{2,6}$/.test(w);
    if (isTicker || lw.length >= 4) out.add(lw);
  }
  // fallback V1: nama memang cuma kata generik ("Quantum") — pakai apa adanya,
  // tapi tetap buang TLD supaya "Com" tidak jadi token buzz.
  // AUDIT F1 (30 Nov): fallback ini dulu TIDAK memeriksa GENERIC_WORDS, jadi
  // nameTokens("kalian") mengembalikan ["kalian"] walau kata itu ada di daftar —
  // guard di buzzTier yang menahannya, bukan nameTokens. Dua lapis yang saling
  // menutupi membuat uji lapis pertama vakum. Sekarang konsisten.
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

/** Buzz tier dari sebaran mention di arsip — buzz cuma MENAIKKAN, bukan penentu. */
export function buzzTier(name: string, archive: BuzzInput[]): "S" | "A" | "B" | "C" | null {
  const tokens = nameTokens(name);
  if (!tokens.length) return null;
  // AUDIT F1 (30 Nov): token generik/pendek bikin buzz PALSU. `\bcom\b` cocok
  // dengan SETIAP domain .com di arsip → kartu "Com" dapat tier S tanpa satu
  // pun orang menyebut proyek itu. Buzz hanya sah kalau tokennya khas.
  // AUDIT F1 (30 Nov): filter `length >= 4` membuang nama proyek SAH yang pendek
  // (KAI/Kaisar, PEX, MMIX, Law, IPX) sehingga 12 kartu kehilangan tier. Panjang
  // bukan ukuran yang benar — yang membedakan nama proyek dari kata umum adalah
  // SPESIFISITAS: seberapa banyak pesan memuat kata itu. "kalian" muncul di
  // ratusan pesan; "pex" di beberapa. Pakai document frequency.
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
    // AUDIT F1 (30 Nov): ambang 25% SALAH untuk korpus ini. Kata umum Indonesia
    // ("kalian" 4,2%, "untuk" 3,8%, "buat" 5,7%) jauh di bawah 25% karena arsip
    // didominasi bahasa Inggris, jadi ambang tinggi tidak menangkap apa pun.
    // Yang benar-benar membedakan = daftar kata (GENERIC_WORDS), bukan frekuensi.
    // df hanya jaring terakhir, dan HANYA pada arsip yang cukup besar: di arsip
    // 20 pesan, satu proyek yang dibahas di semua pesan pun df-nya 100% — ambang
    // relatif di sana membunuh proyek nyata (6 uji lama gagal karena ini).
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

/** Kartu dari heuristik murni — nol LLM. null = bukan peluang. */
/** Fallback nama dari teks — PORT V1 (30 Nov). Dipakai dua jalur: normal dan
 *  jalur "semua link platform". V2 dulu tidak punya ini, jadi pesan tanpa token
 *  ALL-CAPS jatuh ke nama host (kartu "Google" dari play.google.com). */
function nameFromTextFallback(text: string): string {
  // Normalisasi whitespace dulu — teks grup penuh newline ganda; tanpa ini
  // nama bisa keluar sebagai "Rome\n\nOstia".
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

  // 1) Deret kata Kapital di awal teks, buang kata generik ("Check", "Email"),
  //    sisakan maks 2 kata. "Claude Duet Check Email Whitelist" → "Claude Duet".
  // AUDIT F1: pakai BARIS PERTAMA saja. Dulu `flat` menggabung semua baris, jadi
  // "Update Site-e\n\nFlash Quest Live on Krain" jadi "Site-e Flash" — dua
  // potongan judul berbeda disambung jadi satu nama palsu.
  const line1 = (text ?? "").split(/\n+/).map((l) => l.trim()).find((l) => l.length > 0) ?? "";
  const head = line1.match(/^\s*(?:[Uu]pdate\s+|\[[^\]]*\]\s*)?((?:[A-Z][A-Za-z0-9]{2,20}\s*){1,4})/);
  if (head) {
    const words = head[1].trim().split(/\s+/).filter((w) => {
      const lw = w.toLowerCase();
      // kata perintah ("Register", "Update") bukan bagian nama proyek
      return !NAME_DENY.has(w.toUpperCase()) && !GENERIC_WORDS.has(lw) && !TLD_DENY.has(lw);
    });
    // Ambil kata pertama; kata kedua HANYA kalau frasa 2 kata itu muncul utuh
    // di teks sebagai nama diri (bukan lanjutan kalimat). "Site-e Flash" salah
    // karena "Flash" bagian judul lain — proyeknya "Krain" (typo di teks).
    for (const n of [2, 1]) {
      const cand = words.slice(0, n).join(" ");
      const ok = accept(cand);
      if (ok) return ok;
    }
  }

  // 1b) Pola label : nama — "New Airdrops : PEX Coin", "Reward : FCFS".
  //     Nama proyek ada SETELAH titik dua; tanpa ini yang tertangkap label
  //     generiknya ("Airdrops") karena dia kata pertama baris.
  // Ambil frasa penuh (maks 3 kata) — "Dead Letter Club" utuh, bukan "Dead".
  const afterColon = line1.match(/[:：]\s*((?:[A-Z][A-Za-z0-9]{2,20})(?:\s+[A-Z][A-Za-z0-9]{2,20}){0,2})/);
  if (afterColon) {
    const words = afterColon[1].trim().split(/\s+/);
    for (let n = words.length; n >= 1; n--) {
      const ok = accept(words.slice(0, n).join(" "));
      if (ok) return ok;
    }
  }

  // 2) Nama proper tepat sebelum kata kunci proyek ("Site 10 testnet live").
  const kw = flat.match(new RegExp(`\\b([A-Z][A-Za-z0-9]{2,20})\\s+(?:${KM})\\b`));
  if (kw) {
    const ok = accept(kw[1]);
    if (ok) return ok;
  }

  // 3) Pola "X ... is live/here/open" ("Vicehood Checker Is Live").
  //    Tanpa flag /i supaya nama tetap WAJIB kapital; kata kunci ditulis
  //    case-tolerant manual karena teks grup sering Title Case.
  const live = flat.match(/^\s*(?:[Uu]pdate\s+|\[[^\]]*\]\s*)?([A-Z][A-Za-z0-9]{2,20}(?:\s+[A-Z][A-Za-z0-9]{2,20})?)\s+[A-Za-z0-9 ]{0,24}?\b[Ii]s\s+(?:[Ll]ive|[Hh]ere|[Oo]pen|[Bb]ack)\b/);
  if (live) {
    const ok = accept(live[1]);
    if (ok) return ok;
  }

  return "";
}

/** Penanda KETIADAAN struktur pengumuman — obrolan grup.
 *  AUDIT F1: gate kata-kunci TIDAK bisa dipakai di sini. OPPO_GATE dan daftar
 *  ANNOUNCE berbagi 13 dari 22 kata kunci ("airdrop", "testnet", "quest",
 *  "points", "faucet", "campaign", "whitelist", "waitlist", "mainnet", "tge",
 *  "presale", "task", "mint"), jadi gate kedua nyaris tak pernah menolak apa pun
 *  yang sudah lolos yang pertama. Yang membedakan obrolan dari pengumuman BUKAN
 *  kata kunci, tapi BENTUK pesan:
 *   - pengumuman: baris judul pendek + link, sering pakai baris baru & bullet
 *   - obrolan: satu blok prosa panjang tanpa jeda baris, kata ganti orang,
 *     sapaan ("bro", "bang", "kalian"), dan link di TENGAH kalimat
 *  Jadi: tolak kalau mayoritas teks adalah prosa mengalir tanpa struktur. */
const CHAT_MARKER = /\b(bro|bang|mas|kak|gan|min|kalian|kita|saya|aku|gue|gw|lu|lo|kamu|nih|sih|dong|deh|kan|ya|yah|gak|nggak|engga|aja|ajah|banget|bgt)\b/i;

export function looksLikeChat(text: string): boolean {
  const t = (text ?? "").trim();
  if (!t) return true;
  const lines = t.split(/\n+/).map((l) => l.trim()).filter(Boolean);
  // BUG (audit 30 Nov): `hasBullet` dulu menyertakan `lines.length >= 2`, jadi
  // pesan 2 baris SELALU dianggap berbullet dan gate ini praktis mati — hanya
  // menolak 2 dari 511 pesan. Bullet harus benar-benar bullet, bukan sekadar
  // "ada baris baru".
  const longest = Math.max(...lines.map((l) => l.length));
  const hasMarker = CHAT_MARKER.test(t);
  const BULLET = /^[\s]*[-•*➖➡️🪂🎁🏷️💸🔥✅☑️▪︎◦]/u;
  const bulletLines = lines.filter((l) => BULLET.test(l)).length;
  const hasBullet = bulletLines >= 2;
  // Link sosial (t.me/x.com) di baris sendiri BUKAN struktur pengumuman — itu
  // cara orang meneruskan obrolan grup. Pengumuman menautkan situs proyek.
  const onlySocialLinks = lines.length > 0 &&
    lines.filter((l) => /https?:\/\//.test(l)).every((l) => /t\.me\/|telegram\.me\/|x\.com\/|twitter\.com\//.test(l));
  // Pengumuman tidak pernah DIAWALI kata ganti orang / sapaan.
  // "Masih jauh bang token $BASE Jesse belom puas" -> kartu "Masih".
  const LEAD_PRONOUN = /^\s*(masih|untuk|kalian|kita|saya|aku|gue|gw|lu|lo|kamu|yg|yang|jadi|terus|trus|nah|oh|eh|wah|loh|kok|kan|tapi|soalnya|makanya|padahal|kayaknya|kayanya|menurut|btw|bener|benar)\b/i;
  // AUDIT F1c: baris pertama yang MENYAPA ORANG di akhir ("Check Emlig bang",
  // "Lanjut lagi bang Site 28") adalah obrolan. Pengumuman menyapa audiens
  // ("Halo semua") atau tidak menyapa sama sekali — tidak pernah menutup baris
  // judul dengan sapaan individu.
  const ADDRESS_TAIL = /\b(bang|mas|bro|kak|min|gan|sis|guys)\b\s*[,!.]?\s*$/i;
  // AUDIT 30 Nov: semua aturan "obrolan" di bawah memakai BENTUK pesan, dan
  // bentuk itu sama untuk obrolan dan untuk pengumuman yang ditulis santai.
  // Bedanya satu: pengumuman menautkan HALAMAN PROYEK. Terukur — "Saya
  // reminder lagi Buat kalian yg Ikut Garap Oren ... https://site-31.example/airdrop"
  // dibuang sebagai obrolan padahal itu peluang nyata (V1 menangkapnya).
  // Jadi: kalau ada link HALAMAN PROYEK (bukan sosial, bukan platform, bukan
  // tool/infra seperti sol-incinerator), ini bukan obrolan — biar gate kata
  // kunci + nama yang memutuskan. Tanpa link proyek, aturan lama berlaku penuh.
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
  // Prosa mengalir panjang + sapaan/kata ganti tanpa bullet = obrolan.
  if (longest > 120 && hasMarker && !hasBullet && !hasProjectLink) return true;
  // Prosa panjang yang link-nya cuma sosial = obrolan, walau ada baris baru.
  if (longest > 120 && onlySocialLinks && !hasBullet) return true;
  // Satu blok >200 char tanpa struktur bullet juga bukan pengumuman.
  if (longest > 200 && !hasBullet && !hasProjectLink) return true;
  return false;
}

/** Link MARKET (DEX/chart/pair) BUKAN halaman proyek.
 *  Bukti 1 Des: pesan "$LABR ... Register: t.me/LabradorHashBot/app?startapp=..."
 *  menyertakan baris "📌 Market : https://app.ston.fi/swap?..." — link itu
 *  dipakai sebagai halaman proyek dan kartunya lahir bernama "Ston", padahal
 *  Ston adalah DEX tempat token itu diperdagangkan, bukan proyeknya.
 *  Hanya host bursa/grafik YANG path-nya menunjuk pair/swap/chart yang dihitung;
 *  halaman utama bursa tetap boleh jadi halaman proyek. */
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

/** Nama proyek dari handle mini-app Telegram (t.me/<NamaBot>/app?startapp=...).
 *  Bukti 1 Des: "$LABR ... Register: t.me/LabradorHashBot/app?startapp=..." —
 *  satu-satunya penanda proyek di pesan itu adalah handle bot; tanpa ini nama
 *  diambil dari link market dan kartunya salah nama. "Bot" dibuang, CamelCase
 *  dipecah supaya terbaca ("LabradorHash" → "Labrador Hash"). */
export function nameFromTelegramApp(url: string): string {
  let u: URL;
  try {
    u = new URL(url);
  } catch {
    return "";
  }
  const host = u.hostname.toLowerCase().replace(/^www\./, "");
  if (host !== "t.me" && host !== "telegram.me") return "";
  // BESAR-KECIL HURUF ASLI dipertahankan sampai pemecahan CamelCase — kalau
  // handle di-lowercase lebih dulu, "LabradorHash" jadi "labradorhash" dan
  // batas katanya hilang (kartu lahir bernama "Labradorhash").
  const handle = u.pathname.split("/")[1] ?? "";
  // WAJIB berakhiran "bot": kanal/grup (t.me/onlytg, t.me/siteofficial) bukan
  // aplikasi proyek — tanpa syarat ini, nama kanal dipakai sebagai nama proyek
  // dan kartu yang seharusnya null malah lahir.
  if (!/bot$/i.test(handle)) return "";
  const raw = handle.replace(/bot$/i, "");
  if (!raw || raw.length < 3) return "";
  const core = raw.toLowerCase();
  if (GENERIC_WORDS.has(core) || SOCIAL_AGG.has(core)) return "";
  const words = raw.replace(/[-_]+/g, " ").split(" ").filter(Boolean);
  const spaced = words
    // Dua batas kata: huruf kecil→besar (LabradorHash) DAN akronim→kata
    // (LFWallet → "LF Wallet"). Tanpa yang kedua, "LFWallet" lolos utuh.
    .flatMap((w) => w.replace(/([a-z0-9])([A-Z])/g, "$1 $2").replace(/([A-Z]+)([A-Z][a-z])/g, "$1 $2").split(" "))
    .filter(Boolean)
    // "Airdrop"/"App"/"Official" di handle bukan bagian nama proyek —
    // "LFWallet_AirdropBot" harus jadi "LF Wallet", bukan "Lfwallet Airdrop".
    .filter((w) => !GENERIC_WORDS.has(w.toLowerCase()));
  if (!spaced.length) return "";
  return spaced
    .map((w) => (w.length <= 3 && w === w.toUpperCase() ? w : w.charAt(0).toUpperCase() + w.slice(1).toLowerCase()))
    .join(" ");
}

/** Host proyek yang TIDAK PERNAH dikerjakan operator — blok keras.
 *  AUDIT 7 Des: operator menolak semua garapan Galxe. Host galxe.com / p7987ff.example /
 *  galaxy.eco (link project = Galxe) di-drop dari screener; TINA (tina-galxe.
 *  heptone.io) TIDAK kena — host-nya heptone.io, bukan Galxe. */
const DENY_HOST = /(^|\.)(galxe|g\.xyz|galaxy\.eco)(\.|$)/;
export function isDeniedHost(url: string): boolean {
  try {
    return DENY_HOST.test(new URL(url).hostname.toLowerCase());
  } catch {
    return false;
  }
}

/** Nama yang bukan identitas proyek: ref code, hash, TLD, atau kata ganti/kata
 *  umum. Diekspor supaya bisa diuji langsung (jalur chat-gate menutupi kasus
 *  nama ini di pesan asli). */
export function isJunkName(name: string, refs: Set<string>): boolean {
  return (
    refs.has(name.toLowerCase()) ||
    (/^[0-9A-F]{6,}$/.test(name) && !/[AEIOUY]/.test(name.slice(0, 4))) ||
    TLD_DENY.has(name.toLowerCase()) ||
    GENERIC_WORDS.has(name.toLowerCase())
  );
}

/** Digest/recap = SATU pesan berisi BANYAK proyek ("Daily Recap ASC", "AIRDROP
 *  TODAY …"). Kalau diloloskan, lahir kartu bernama "ASC"/"YESTERDAY" (terukur
 *  di simulasi P0). Gate ini menahannya; lane split LLM menyusul. */
const DIGEST = /daily recap|\bairdrop today\b|\brecap\b|roundup|yesterday\b[\s\S]{0,80}\btoday\b/i;
export function looksLikeDigest(text: string): boolean {
  return DIGEST.test(text ?? "");
}

/** Gate terakhir yang menggugurkan pesan — dibaca poll untuk tabel screen_rejects.
 *  Node satu request satu thread, jadi satu variabel modul cukup. */
let LAST_GATE = "";
export const lastGate = (): string => LAST_GATE;

export function screenMessage(text: string, archive: BuzzInput[], hiddenLinks?: string[]): ScreenVerdict | null {
  LAST_GATE = "";
  // P0 screener (9 Des): URL "buat tautan" tidak ada di teks — suntik sebelum gate.
  // Terukur: 17/79 pesan gugur "tanpa URL" sebenarnya punya URL di entities.
  const hidden = (hiddenLinks ?? []).filter((u) => /^https?:\/\//i.test(u));
  // Hanya kalau teks memang tak punya URL: kalau tidak, link tambahan bisa
  // menggeser nama/primary kartu yang sudah benar.
  if (hidden.length && !/https?:\/\//i.test(text)) text = text.trimEnd() + "\n" + hidden.join("\n");
  if (!OPPO_GATE.test(text)) { LAST_GATE = "keyword"; return null; }
  if (looksLikeDigest(text)) { LAST_GATE = "digest"; return null; }
  // Obrolan grup bukan peluang — cek BENTUK pesan, bukan kata kunci.
  if (looksLikeChat(text)) { LAST_GATE = "chat"; return null; }
  const first = firstUrl(text);
  if (!first) { LAST_GATE = "nohttp"; return null; }
  const links = extractLinks(text);
  // P0 (9 Des): SEMUA link menunjuk artikel/blog = berita, bukan aksi garap.
  // Terukur: kartu "Komisi Eropa" dari channel-aer.example/id/blogs/...
  // Pengecualian: blog KAMPANYE ("/blog/campaigns/...") tetap halaman aksi —
  // terukur false positive "#74 Trustwallet Gacha". Kata aksi di path = bukan berita.
  // Diuji pada PATH saja: host "channel-aer.example" memuat kata "airdrop" dan
  // dulu melumpuhkan gate ini di semua link host tersebut.
  const ARTICLE = /\/(blog|blogs|news|articles?|posts?)\//i;
  const ACTION_IN_PATH = /(campaign|quest|claim|airdrop|mint|register|waitlist|launch|event|giveaway)/i;
  const pathOf = (u: string): string => { try { return new URL(u).pathname; } catch { return ""; } };
  if (links.length && links.every((u) => ARTICLE.test(pathOf(u)) && !ACTION_IN_PATH.test(pathOf(u)))) {
    LAST_GATE = "news"; return null;
  }
  // Blok keras project Galxe (link proyek galxe.com/p7987ff.example/galaxy.eco).
  if (links.some(isDeniedHost)) { LAST_GATE = "denyhost"; return null; }
  // Link pertama sering bukan halaman proyek: kanal sosial (t.me / x.com / youtube)
  // atau infra (bridge/faucet/explorer). Dulu kasus sosial langsung `return null`
  // → kartu hilang total; kasus infra cuma bikin nama proyek ngawur. Sekarang
  // keduanya dilewati: pakai link pertama yang benar-benar halaman proyek.
  // AUDIT F1 (30 Nov): app store / form / docs / marketplace = PLATFORM, bukan
  // proyek. Dulu "play.google.com" dipakai jadi nama → kartu bernama "Google".
  const SOCIAL = /t\.me\/|telegram\.me\/|x\.com\/|twitter\.com\/|youtu/i;
  const PLATFORM = /play\.google\.com|apps\.apple\.com|docs\.google\.com|forms\.(gle|office)|drive\.google\.com|zohopublic|surveymonkey|typeform|notion\.(so|site)|gitbook\.io|medium\.com|substack\.com|linktr\.ee|opensea\.io|magiceden\.io|galxe\.com|zealy\.io|layer3\.xyz|taskonx\.xyz|questn\.com|gleam\.io|airdrop\.io|docs\.[a-z0-9-]+\./i;
  const unusable = (u: string) => SOCIAL.test(u) || PLATFORM.test(u) || isInfraUrl(u) || isMarketLink(u);
  const firstUsable = unusable(first) ? links.find((u) => u && !unusable(u)) : first;
  // AUDIT F1: kalau SEMUA link platform/sosial tapi TEKS menyebut proyek jelas
  // ("Bitget Exchange survey", "Update Vicehood"), kartu tetap dibuat dengan
  // link platform apa adanya — lebih baik kartu dengan link sekunder daripada
  // peluang nyata hilang total. Nama tetap wajib dari teks, bukan dari host.
  if (!firstUsable) {
    // PORT V1: link quest platform (galxe/zealy/layer3/questn/taskonx) membawa
    // HANDLE proyek di path — itu nama terbaik, lebih akurat daripada teks.
    const fromPlatform = links.map(nameFromQuestPlatform).find(Boolean) ?? "";
    // AUDIT 1 Des: handle mini-app Telegram juga sumber nama sah di cabang ini.
    // Pesan "$LABR ... Register: t.me/LabradorHashBot/app?startapp=..." hanya
    // punya penanda proyek di handle bot; tanpa ini seluruh kartunya hilang.
    const fromTgApp = links.map(nameFromTelegramApp).find(Boolean) ?? "";
    const fromText = fromPlatform || fromTgApp || projectNameFromText(text) || nameFromTextFallback(text);
    if (!fromText) { LAST_GATE = "name"; return null; }
    // AUDIT F1d (30 Nov): cabang ini dulu MENGUNCI tier "B" dan melewati
    // buzzTier sepenuhnya, jadi kartu yang seluruh link-nya platform/sosial
    // tidak pernah bisa naik ke A — notifikasinya hilang tanpa error. Terukur:
    // 7 kartu (Tap Tap, Site 28, Site-k Still, Site-c x3, Land) punya buzz A
    // tapi tersimpan B. Buzz tetap cuma MENAIKKAN, sama seperti jalur normal.
    const buzzPlat = buzzTier(fromText, archive);
    const tierPlat: "S" | "A" | "B" | "C" = buzzPlat === "S" || buzzPlat === "A" ? buzzPlat : "B";
    return { name: fromText.slice(0, 80), link: first, links, tier: tierPlat, quest_type: guessQuestType(text) };
  }
  const link = firstUsable;
  let name = projectNameFromText(text);
  // Urutan V1: teks dulu, host belakangan. Host cuma jaring terakhir — nama
  // dari host sering salah ("Romeprotocol" untuk proyek "Rome"/"Ostia").
  if (!name) name = nameFromTextFallback(text);
  // PORT V1 (30 Nov): handle platform dulu, baru host. Host cuma jaring terakhir.
  if (!name) name = nameFromQuestPlatform(link);
  // CATATAN (1 Des): nameFromTelegramApp TIDAK dipakai di jalur ini. Di sini
  // sudah ada link proyek nyata, dan host-nya selalu menghasilkan nama — jadi
  // menaruh handle bot di sini tidak pernah terbukti mengubah apa pun (mutan
  // yang menghapusnya lolos uji). Aturan yang tidak bisa dibuktikan tidak
  // dipasang; handle bot hanya dipakai di cabang "semua link platform/sosial"
  // di bawah, tempat ia satu-satunya penanda.
  if (!name) name = ecoNameFromUrl(link, nameFromTextFallback(text));
  if (!name) name = nameFromTextFallback(text);
  if (!name) { LAST_GATE = "name"; return null; }
  // Guard akhir AUDIT F1: nama yang isinya cuma ref code / hash / TLD bukan kartu.
  const refs = refCodesOf(text);
  if (isJunkName(name, refs)) { LAST_GATE = "name"; return null; }
  // Nama yang SEMUA katanya generik ("Airdrops", "New Airdrops") bukan identitas.
  // AUDIT 1 Des (terukur): aturan ini juga membuang nama ASLI yang kebetulan
  // tersusun dari kata umum — "DROP KITTY" (site-11.example) hilang total karena
  // "code" dan "kitty" dua-duanya ada di GENERIC_WORDS. Pembedanya bukti
  // struktural: kalau host halaman proyek memuat nama itu tanpa pemisah
  // (site-11.example ⊃ "dropkitty"), namanya nyata. Tanpa bukti itu, tolak.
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
  const tier = buzz === "S" || buzz === "A" ? buzz : base; // buzz cuma menaikkan
  return { name: name.slice(0, 80), link, links, tier, quest_type: guessQuestType(text) };
}
