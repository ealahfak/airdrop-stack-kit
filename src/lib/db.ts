import Database from "better-sqlite3";
import path from "path";
import fs from "fs";

const dir = path.join(process.cwd(), "data");
fs.mkdirSync(dir, { recursive: true });

const db = new Database(path.join(dir, "airdrop.db"));
db.pragma("journal_mode = WAL");
db.pragma("busy_timeout = 5000");
// FKs are declared in the schema (REFERENCES projects/tasks) but SQLite disables them
// by default — without this line ON DELETE CASCADE never fires (P1 16 Dec).
db.pragma("foreign_keys = ON");

// This schema is a MIRROR of the live DB (the F2-F5a migration result). CREATE IF NOT EXISTS
// a no-op on an existing DB — the manual additive migration is still REQUIRED (explicit ALTER).
db.exec(`
CREATE TABLE IF NOT EXISTS opportunities (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tg_msg_id INTEGER, chat TEXT NOT NULL, name TEXT NOT NULL,
  tier TEXT CHECK (tier IN ('S','A','B','C')),
  links_json TEXT, body TEXT,
  status TEXT DEFAULT 'new' CHECK (status IN ('new','garap','done','skip','acc','dup','valid','needs_operator')),
  outcome TEXT, reward TEXT, created_at TEXT, updated_at TEXT,
  quest_type TEXT, proof_json TEXT, enrichment TEXT,
  queue TEXT DEFAULT 'card'
);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY,
  chat TEXT NOT NULL,
  msg_id INTEGER NOT NULL,
  text TEXT,
  date TEXT,
  reactions INTEGER DEFAULT 0, replies INTEGER DEFAULT 0,
  UNIQUE(chat, msg_id)
);
-- P3 screener (9 Dec): an auditable reject trail. rescued=1 when the layer
-- the rescue LLM turns it into a card.
CREATE TABLE IF NOT EXISTS screen_rejects (
  chat TEXT NOT NULL,
  msg_id INTEGER NOT NULL,
  gate TEXT NOT NULL,
  text TEXT,
  rescued INTEGER NOT NULL DEFAULT 0,
  at TEXT NOT NULL,
  PRIMARY KEY (chat, msg_id)
);
CREATE TABLE IF NOT EXISTS alerts (
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL,
  level TEXT NOT NULL CHECK (level IN ('info','warn','crit')),
  message TEXT NOT NULL,
  acked INTEGER DEFAULT 0,
  created_at TEXT
);
CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY,
  value TEXT
);
CREATE TABLE IF NOT EXISTS usage_daily (
  day TEXT PRIMARY KEY,
  calls INTEGER DEFAULT 0,
  ok INTEGER DEFAULT 0,
  fail INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS projects (
  id INTEGER PRIMARY KEY,
  opp_id INTEGER,
  name TEXT NOT NULL,
  url TEXT,
  category TEXT DEFAULT 'other',
  status TEXT DEFAULT 'active' CHECK (status IN ('active','done','arsip')),
  reff TEXT, notes TEXT,
  created_at TEXT, updated_at TEXT,
  workspace TEXT
);
CREATE TABLE IF NOT EXISTS tasks (
  id INTEGER PRIMARY KEY,
  project_id INTEGER NOT NULL REFERENCES projects(id),
  title TEXT NOT NULL,
  freq TEXT DEFAULT 'daily' CHECK (freq IN ('once','daily','weekly')),
  link TEXT, chain TEXT,
  last_done_date TEXT,
  created_at TEXT,
  kind TEXT NOT NULL DEFAULT 'manual' -- manual | cron (F5b lane cron)
);
CREATE TABLE IF NOT EXISTS exec_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  at TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('start','step','done','fail','gate','park','kill','notice')),
  card TEXT,
  detail TEXT
);
-- F5b: executor runs and their steps. These two tables used to exist only in a DB built by
-- manual migration, not in the schema, so a fresh install crashed with "no such table: exec_runs".
CREATE TABLE IF NOT EXISTS exec_runs (
  id TEXT PRIMARY KEY,
  card_id INTEGER,
  template TEXT,
  identity TEXT,
  status TEXT,
  started_at TEXT,
  ended_at TEXT,
  verdict TEXT,
  reason TEXT,
  evidence_json TEXT,
  steps INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS exec_steps (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id TEXT NOT NULL,
  seq INTEGER NOT NULL,
  at TEXT,
  verb TEXT,
  label TEXT,
  ok INTEGER,
  detail TEXT
);
CREATE INDEX IF NOT EXISTS idx_steps_run ON exec_steps(run_id, seq);
-- Dipakai scripts/hat-screen-llm.py (penyelamat LLM lapis 2). Script bikin sendiri
-- at run time; declared here so a new DB schema matches the live DB
-- and any query touching it never hits "no such table".
CREATE TABLE IF NOT EXISTS screen_llm_judged (
  chat TEXT NOT NULL,
  msg_id INTEGER NOT NULL,
  opportunity INTEGER,
  at TEXT NOT NULL,
  PRIMARY KEY (chat, msg_id)
);
CREATE TABLE IF NOT EXISTS task_logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  day TEXT NOT NULL,
  auto INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE(task_id, day)
);
CREATE TABLE IF NOT EXISTS daily_quest_sets (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  day TEXT NOT NULL,
  quests_json TEXT NOT NULL,
  source TEXT,
  fetched_at TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE(project_id, day)
);
CREATE TABLE IF NOT EXISTS cron_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  cron_name TEXT NOT NULL,
  day TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('ok','fail')),
  detail TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_cron_events_proj ON cron_events(project_id, created_at);

-- F2 (7 Dec): bridge between tracker cards and aa quests (autopilot). A NEW table, not a
-- column (F0/F1 pattern: ALTER on a hot column duplicates it and every SQL template must be
-- recounted). UNIQUE(aa_quest_id) stops a sync re-run from duplicating rows.
CREATE TABLE IF NOT EXISTS aa_sync (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  aa_quest_id TEXT NOT NULL UNIQUE,
  opp_id INTEGER,
  source TEXT DEFAULT 'radar',
  status TEXT DEFAULT 'mapped',
  updated_at TEXT NOT NULL
);

-- Option D, point 2: project enrichment (LLM research like an Opportunities card — additive).
-- Columns are migrated MANUALLY into the live DB (explicit ALTER); this block is for a NEW DB.
-- SQLite has no ADD COLUMN IF NOT EXISTS — guarded manually through a pragma in JS.
`);

// projects.enrichment column (option D) — additive, manual guard (SQLite has no IF NOT EXISTS for columns)
// Next.js workers evaluate this module IN PARALLEL on a new DB: check-then-ALTER can race
// and trigger "duplicate column name". try/catch = idempotent under the race.
function addCol(table: string, col: string, decl: string) {
  const cols = (db.prepare(`PRAGMA table_info(${table})`).all() as Array<{ name: string }>).map((r) => r.name);
  if (cols.includes(col)) return;
  try { db.exec(`ALTER TABLE ${table} ADD COLUMN ${col} ${decl}`); } catch { /* another worker already added it */ }
}
addCol("projects", "enrichment", "TEXT");
// Columns the fast-path routes use that previously existed only in manually
// migrated DBs: /api/projects reads projects.mode + writes projects.phase, and
// /api/exec/research writes opportunities.llm_evaluated. Without this the
// Projects page & the re-analyse button return 500 on a fresh install.
addCol("projects", "mode", "TEXT");
addCol("projects", "phase", "TEXT");
addCol("opportunities", "llm_evaluated", "TEXT");

// P0 screener (9 Dec): "link button" URLs live in entities, not in the text.
// Two-lane queue (13 Dec): 'daily' = recurring routine (no quota), 'card' =
// new cards (capped by exec_daily_max). Explicit ALTER — CREATE IF NOT EXISTS
// is a no-op on an existing DB.
addCol("opportunities", "queue", "TEXT DEFAULT 'card'");
addCol("messages", "links", "TEXT");

// Builds before 15 Dec wrote the old status CHECK (without 'valid'/'needs_operator')
// → the executor crashed with "CHECK constraint failed: status IN (...)". SQLite cannot
// ALTER a CHECK, so the table is rebuilt ONCE when its DDL is still the old version.
// Idempotent: a new DB already has 'needs_operator' in the CREATE above → the block is skipped.
{
  const ddl =
    ((db.prepare("SELECT sql FROM sqlite_master WHERE type='table' AND name='opportunities'").get() as
      | { sql?: string }
      | undefined)?.sql) ?? "";
  if (ddl && !ddl.includes("needs_operator")) {
    const cols = (db.prepare("PRAGMA table_info(opportunities)").all() as Array<{ name: string }>).map((r) => r.name);
    const keep = ["id","tg_msg_id","chat","name","tier","links_json","body","status","outcome","reward",
      "created_at","updated_at","quest_type","proof_json","enrichment","llm_evaluated","queue"].filter((c) => cols.includes(c));
    try {
      db.exec("BEGIN");
      db.exec("ALTER TABLE opportunities RENAME TO _opp_old");
      db.exec(`
CREATE TABLE opportunities (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tg_msg_id INTEGER, chat TEXT NOT NULL, name TEXT NOT NULL,
  tier TEXT CHECK (tier IN ('S','A','B','C')),
  links_json TEXT, body TEXT,
  status TEXT DEFAULT 'new' CHECK (status IN ('new','garap','done','skip','acc','dup','valid','needs_operator')),
  outcome TEXT, reward TEXT, created_at TEXT, updated_at TEXT,
  quest_type TEXT, proof_json TEXT, enrichment TEXT, llm_evaluated TEXT,
  queue TEXT DEFAULT 'card'
);`);
      db.exec(`INSERT INTO opportunities (${keep.join(",")}) SELECT ${keep.join(",")} FROM _opp_old`);
      db.exec("DROP TABLE _opp_old");
      db.exec("COMMIT");
    } catch {
      try { db.exec("ROLLBACK"); } catch { /* already rolled back */ }
    }
  }
}

export default db;
