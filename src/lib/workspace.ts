import db from "./db";
import fs from "fs";
import path from "path";

const AIRDROP_ROOT = "./workspace";
const TEMPLATE_DIR = "./templates/_template";
const SLUG_RE = /^[a-z0-9-]{2,40}$/;

/** strict slug: lowercase, [^a-z0-9]→-, collapse, trim, max 40. Empty = fails the gate. */
export function slugify(name: string): string {
  return name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 40)
    .replace(/-+$/g, "");
}

/**
 * Name collision — NOT blind reuse: the folder is reused ONLY when its meta.json
 * carries the same tracker_project_id (re-adopting the same project). Otherwise (different id,
 * zero, broken/missing meta) → the slug is suffixed (-2, -3, ...).
 */
function resolveSlug(base: string, projectId: number): string {
  let slug = base;
  for (let n = 2; n < 100; n++) {
    const metaPath = path.join(AIRDROP_ROOT, slug, "meta.json");
    if (!fs.existsSync(metaPath)) return slug;
    try {
      if (JSON.parse(fs.readFileSync(metaPath, "utf8")).tracker_project_id === projectId) return slug;
    } catch {
      /* broken meta = not our project → suffix */
    }
    slug = `${base}-${n}`;
  }
  return `${base}-${Date.now()}`; // guards against an infinite loop — practically never hit
}

/** substitutes {{NAME}} {{SLUG}} {{TYPE}} {{CHAINS}} {{DEADLINE}} {{CREATED}} {{PATH}} {{NOW}} — files without placeholders are skipped */
function substituteTree(dir: string, vars: Record<string, string>): void {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      substituteTree(p, vars);
      continue;
    }
    const text = fs.readFileSync(p, "utf8");
    if (!text.includes("{{")) continue;
    let out = text;
    for (const [k, v] of Object.entries(vars)) out = out.split(`{{${k}}}`).join(v);
    fs.writeFileSync(p, out);
  }
}

export type ScanLite = {
  certainty: string;
  tasks: unknown[];
  endpoints: string[];
  scanned_at: string;
  error?: string;
  project_type?: string[];
  project_type_evidence?: Record<string, string>;
  signup_required?: { account: string; evidence: string; required: boolean }[];
};

export type WorkspaceOpts = {
  assets?: string[];
  templates?: string[];
  chains?: string[];
  scan?: ScanLite | null;
};

/** write/refresh the tracker's own files (meta.json last = the "complete" marker) */
function writeTrackerFiles(
  dir: string,
  projectId: number,
  name: string,
  slug: string,
  opts: WorkspaceOpts,
  now: string,
  finalDir: string,
): void {
  substituteTree(dir, {
    NAME: name,
    SLUG: slug,
    TYPE: "airdrop",
    CHAINS: JSON.stringify(opts.chains ?? []),
    DEADLINE: "",
    CREATED: now,
    PATH: finalDir,
    NOW: now,
  });

  const metaPath = path.join(dir, "meta.json");
  let meta: Record<string, unknown> = {};
  try {
    meta = JSON.parse(fs.readFileSync(metaPath, "utf8"));
  } catch {
    /* meta missing/broken (odd reuse path) — create a minimal one */
  }
  meta.tracker_project_id = projectId;
  meta.assets = opts.assets ?? [];
  meta.templates = opts.templates ?? [];
  if (opts.scan?.project_type) meta.project_type = opts.scan.project_type;
  if (opts.scan?.signup_required) meta.signup_required = opts.scan.signup_required;
  if (opts.chains) meta.chains = opts.chains; // the template has a literal [], not {{CHAINS}}
  fs.writeFileSync(metaPath, JSON.stringify(meta, null, 2));

  fs.writeFileSync(
    path.join(dir, "config.json"),
    JSON.stringify(
      {
        asset: (opts.assets ?? [])[0] ?? null,
        templates: opts.templates ?? [],
        schedule: null, // filled in Phase 3 (Stage 4 BRANCH)
        kill_switch: false,
      },
      null,
      2,
    ),
  );

  if (opts.scan) {
    const notesDir = path.join(dir, "notes");
    fs.mkdirSync(notesDir, { recursive: true });
    const s = opts.scan;
    fs.writeFileSync(
      path.join(notesDir, "scan.md"),
      [
        `# Scan — ${name}`,
        "",
        `- certainty: ${s.certainty}`,
        `- scanned_at: ${s.scanned_at}`,
        ...(s.error ? [`- error: ${s.error}`] : []),
        "",
        "## Tipe project",
        ...(s.project_type ?? []).map((t) => `- ${t}`),
        "",
        "## Type evidence (page quotes)",
        ...Object.entries(s.project_type_evidence ?? {}).map(([k, v]) => `- **${k}**: ${v}`),
        "",
        "## Signups required",
        ...(s.signup_required ?? []).map((x) => `- [${x.required ? "required" : "optional"}] ${x.account} — ${x.evidence}`),
        "",
        "## Task terdeteksi",
        ...(s.tasks ?? []).map((t) => `- ${JSON.stringify(t)}`),
        "",
        "## Endpoint",
        ...(s.endpoints ?? []).map((e) => `- ${e}`),
        "",
      ].join("\n"),
    );
  }
}

/**
 * Delete the workspace folder of ONE project (used by unadopt). STRICT validation —
 * fail closed, no auto-delete when in doubt:
 * - the path must resolve INSIDE ./workspace (not the root itself)
 * - if meta.json exists + carries tracker_project_id, it must match projectId
 *   (legacy without the field = pass; symlink = no auto-delete)
 * A zero/empty path = ok (nothing is deleted, not an error).
 */
export function removeWorkspaceDir(workspace: string | null | undefined, projectId?: number): { ok: boolean; error?: string } {
  if (!workspace) return { ok: true };
  const root = path.resolve(AIRDROP_ROOT);
  const dir = path.resolve(workspace);
  if (dir === root || !dir.startsWith(root + path.sep)) {
    return { ok: false, error: `path outside the workspace root (${workspace}) — no auto-delete` };
  }
  if (!fs.existsSync(dir)) return { ok: true }; // it is already gone
  try {
    if (fs.lstatSync(dir).isSymbolicLink()) {
      return { ok: false, error: "workspace is a symlink — no auto-delete" };
    }
  } catch (e) {
    return { ok: false, error: (e as Error).message };
  }
  // does meta.json match the project? (prevents deleting someone else's folder on a stray path)
  const metaPath = path.join(dir, "meta.json");
  if (projectId !== undefined && fs.existsSync(metaPath)) {
    try {
      const meta = JSON.parse(fs.readFileSync(metaPath, "utf8")) as { tracker_project_id?: number };
      if (meta.tracker_project_id !== undefined && meta.tracker_project_id !== projectId) {
        return { ok: false, error: `meta.json holds project ${meta.tracker_project_id}, not ${projectId} — no auto-delete` };
      }
    } catch {
      /* broken meta — allow the delete (the folder does belong to this project) */
    }
  }
  try {
    fs.rmSync(dir, { recursive: true, force: true });
    return { ok: true };
  } catch (e) {
    return { ok: false, error: (e as Error).message };
  }
}

/**
 * Create the workspace folder ./workspace/<slug>/ from _template.
 * Throws on failure — the caller decides on adoption (folder failure ≠ adopt failure).
 * The final path is recorded in projects.workspace; registry.json is NOT touched.
 */
export function createWorkspace(projectId: number, name: string, opts: WorkspaceOpts = {}): string {
  const slugified = slugify(name);
  const base = SLUG_RE.test(slugified) ? slugified : `airdrop-${projectId}`;
  const slug = resolveSlug(base, projectId);
  const finalDir = path.join(AIRDROP_ROOT, slug);
  const tmpDir = path.join(AIRDROP_ROOT, `.tmp-${slug}`);
  const now = new Date().toISOString();

  fs.mkdirSync(AIRDROP_ROOT, { recursive: true });

  if (fs.existsSync(finalDir)) {
    // reuse (same tracker_project_id) — refresh the tracker files, do NOT delete old evidence/ledger
    writeTrackerFiles(finalDir, projectId, name, slug, opts, now, finalDir);
  } else {
    fs.rmSync(tmpDir, { recursive: true, force: true }); // leftover tmp, already dead
    fs.cpSync(TEMPLATE_DIR, tmpDir, { recursive: true });
    try {
      writeTrackerFiles(tmpDir, projectId, name, slug, opts, now, finalDir);
      fs.renameSync(tmpDir, finalDir); // atomic — renamed in one step
    } catch (e) {
      fs.rmSync(tmpDir, { recursive: true, force: true }); // failed midway → rm the tmp only
      throw e;
    }
  }

  db.prepare("UPDATE projects SET workspace = ? WHERE id = ?").run(finalDir, projectId);
  return finalDir;
}
