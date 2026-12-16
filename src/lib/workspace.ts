import db from "./db";
import fs from "fs";
import path from "path";

const AIRDROP_ROOT = "./workspace";
const TEMPLATE_DIR = "./templates/_template";
const SLUG_RE = /^[a-z0-9-]{2,40}$/;

/** slug ketat: lowercase, [^a-z0-9]→-, collapse, trim, max 40. Kosong = nggak lolos gate. */
export function slugify(name: string): string {
  return name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 40)
    .replace(/-+$/g, "");
}

/**
 * Tabrakan nama — BUKAN reuse buta: folder dipakai ulang HANYA kalau meta.json-nya
 * punya tracker_project_id sama (re-adopt project yang sama). Selain itu (beda id,
 * nol, meta rusak/hilang) → slug di-suffix (-2, -3, ...).
 */
function resolveSlug(base: string, projectId: number): string {
  let slug = base;
  for (let n = 2; n < 100; n++) {
    const metaPath = path.join(AIRDROP_ROOT, slug, "meta.json");
    if (!fs.existsSync(metaPath)) return slug;
    try {
      if (JSON.parse(fs.readFileSync(metaPath, "utf8")).tracker_project_id === projectId) return slug;
    } catch {
      /* meta rusak = bukan project kita → suffix */
    }
    slug = `${base}-${n}`;
  }
  return `${base}-${Date.now()}`; // jaga loop tak hingga — praktis nggak kena
}

/** substitusi {{NAME}} {{SLUG}} {{TYPE}} {{CHAINS}} {{DEADLINE}} {{CREATED}} {{PATH}} {{NOW}} — file tanpa placeholder dilewati */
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

/** tulis/refresh file khas tracker (meta.json terakhir = penanda "lengkap") */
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
    /* meta hilang/rusak (reuse path aneh) — bikin minimal */
  }
  meta.tracker_project_id = projectId;
  meta.assets = opts.assets ?? [];
  meta.templates = opts.templates ?? [];
  if (opts.scan?.project_type) meta.project_type = opts.scan.project_type;
  if (opts.scan?.signup_required) meta.signup_required = opts.scan.signup_required;
  if (opts.chains) meta.chains = opts.chains; // template punya [] literal, bukan {{CHAINS}}
  fs.writeFileSync(metaPath, JSON.stringify(meta, null, 2));

  fs.writeFileSync(
    path.join(dir, "config.json"),
    JSON.stringify(
      {
        asset: (opts.assets ?? [])[0] ?? null,
        templates: opts.templates ?? [],
        schedule: null, // diisi Fase 3 (Stage 4 CABANG)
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
        "## Bukti tipe (kutipan halaman)",
        ...Object.entries(s.project_type_evidence ?? {}).map(([k, v]) => `- **${k}**: ${v}`),
        "",
        "## Signup yang dibutuhkan",
        ...(s.signup_required ?? []).map((x) => `- [${x.required ? "wajib" : "opsional"}] ${x.account} — ${x.evidence}`),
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
 * Hapus folder workspace SATU project (dipakai unadopt). Validasi KETAT —
 * fail closed, nol auto-hapus kalau ragu:
 * - path harus resolve ke DALAM ./workspace (bukan root-nya sendiri)
 * - kalau meta.json ada + punya tracker_project_id, harus cocok projectId
 *   (legacy tanpa field = lolos; symlink = nol auto-hapus)
 * Path nol/kosong = ok (nggak ada yang dihapus, bukan error).
 */
export function removeWorkspaceDir(workspace: string | null | undefined, projectId?: number): { ok: boolean; error?: string } {
  if (!workspace) return { ok: true };
  const root = path.resolve(AIRDROP_ROOT);
  const dir = path.resolve(workspace);
  if (dir === root || !dir.startsWith(root + path.sep)) {
    return { ok: false, error: `path di luar workspace root (${workspace}) — nol auto-hapus` };
  }
  if (!fs.existsSync(dir)) return { ok: true }; // sudah nggak ada
  try {
    if (fs.lstatSync(dir).isSymbolicLink()) {
      return { ok: false, error: "workspace adalah symlink — nol auto-hapus" };
    }
  } catch (e) {
    return { ok: false, error: (e as Error).message };
  }
  // meta.json cocok project? (anti hapus folder orang lain kalau path nyasar)
  const metaPath = path.join(dir, "meta.json");
  if (projectId !== undefined && fs.existsSync(metaPath)) {
    try {
      const meta = JSON.parse(fs.readFileSync(metaPath, "utf8")) as { tracker_project_id?: number };
      if (meta.tracker_project_id !== undefined && meta.tracker_project_id !== projectId) {
        return { ok: false, error: `meta.json nyimpun project ${meta.tracker_project_id}, bukan ${projectId} — nol auto-hapus` };
      }
    } catch {
      /* meta rusak — izinkan hapus (folder memang milik project ini) */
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
 * Bikin folder workspace ./workspace/<slug>/ dari _template.
 * Throw kalau gagal — pemanggil yang putusin adopt-nya (folder gagal ≠ adopt gagal).
 * Path final dicatat ke projects.workspace; registry.json TIDAK disentuh.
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
    // reuse (tracker_project_id sama) — refresh file tracker, JANGAN hapus evidence/ledger lama
    writeTrackerFiles(finalDir, projectId, name, slug, opts, now, finalDir);
  } else {
    fs.rmSync(tmpDir, { recursive: true, force: true }); // sisa tmp keburu mati
    fs.cpSync(TEMPLATE_DIR, tmpDir, { recursive: true });
    try {
      writeTrackerFiles(tmpDir, projectId, name, slug, opts, now, finalDir);
      fs.renameSync(tmpDir, finalDir); // atomic — keganti nama sekali jadi
    } catch (e) {
      fs.rmSync(tmpDir, { recursive: true, force: true }); // gagal di tengah → rm tmp doang
      throw e;
    }
  }

  db.prepare("UPDATE projects SET workspace = ? WHERE id = ?").run(finalDir, projectId);
  return finalDir;
}
