#!/usr/bin/python3
"""hat-validate.py — gerbang validasi kartu `valid` sebelum masuk antrean `acc`.

Deterministik, NOL LLM. Empat syarat (semua harus ✓ untuk verdict `ready`):

  1. template     — ada YAML di QUEST_DIR yang cocok by domain dasar + env
  2. template_ok  — `aa quest validate <id>` exit 0 DAN template punya blok `verify:`
  3. page         — URL kartu balas HTTP < 400, bukan challenge Cloudflare/JS
  4. identity     — kalau template butuh wallet, wrapper `wallet address <label>` jalan

Tulis hasil ke settings `validate:<id>` (JSON), lepas `validate_busy`, catat
`exec_events` kind=gate (detail berawalan "validate"). TIDAK PERNAH mengubah `status` kartu — promosi ke
`acc` tetap keputusan operator (tombol "Masuk antrean").

Pakai:
  hat-validate.py --id 49
  hat-validate.py --id 49 --json
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

HOME = Path.home()
AA_BIN = os.environ.get("HAT_AA_BIN", str(Path("aa")))
def _quest_dir() -> Path:
    """HAT_QUEST_DIR → HAT_AA_HOME/quests → ~/.airdrop-agent/quests.

    Dulu default langsung $HOME/.airdrop-agent/quests, jadi instalasi di
    data/aa-home memvalidasi folder kosong (audit 16 Des, P0 #7).
    """
    if os.environ.get("HAT_QUEST_DIR"):
        return Path(os.environ["HAT_QUEST_DIR"])
    if os.environ.get("HAT_AA_HOME"):
        return Path(os.environ["HAT_AA_HOME"]) / "quests"
    return Path.home() / ".airdrop-agent" / "quests"


QUEST_DIR = _quest_dir()
DB_PATH = os.environ.get("HAT_DB", str(Path("data/airdrop.db")))
WM_BIN = os.environ.get("HAT_WM_BIN", str(Path("vendor/wallet-management/src/wallet")))
WM_LABEL = os.environ.get("HAT_WM_LABEL", "executor1")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/139.0.0.0 Safari/537.36")


# ---------- template matching (cermin scripts/hat-exec.py) ----------
def host_of(url: str) -> str:
    h = (urlparse(url).hostname or "").lower()
    for prefix in ("www.", "app.", "dapp."):
        if h.startswith(prefix):
            h = h[len(prefix):]
    return h


def env_of(host: str) -> str:
    labels = (host or "").split(".")
    for name in ("testnet", "devnet", "staging", "sepolia"):
        if name in labels:
            return name
    return "mainnet"


def verify_block(d: dict) -> bool:
    """Template punya blok `verify:` top-level?

    BUG (audit 14 Des, F-08): dulu dicek `"verify:" in read_text()` — substring
    mentah. Template tanpa verify sama sekali tetap lolos kalau kata "verify:"
    muncul di komentar, di dalam string `eval`, atau di nilai `url`. Sekarang
    dibaca dari YAML yang sudah diparse; `verify:` kosong (None) tetap dihitung
    punya blok (validasi isinya urusan `aa quest validate`).
    """
    if "verify" not in d:
        return False
    return d["verify"] is not False


def load_templates() -> list[dict]:
    out: list[dict] = []
    if not QUEST_DIR.is_dir():
        return out
    try:
        import yaml  # noqa: PLC0415  (system python3 punya pyyaml)
    except Exception as exc:  # pragma: no cover
        print(f"YAML GAGAL: {exc}", file=sys.stderr)
        return out
    for p in sorted(QUEST_DIR.glob("*.yaml")):
        # Samakan dengan hat-exec: backup & file tersembunyi bukan template hidup.
        # Tanpa filter ini, `hat-validate --id N` bisa "menemukan" template dari
        # salinan .bak yang sudah dikarantina (mis. quest yang sengaja dimatikan).
        if p.name.startswith(".") or ".bak" in p.name:
            continue
        try:
            d = yaml.safe_load(p.read_text(errors="replace")) or {}
        except Exception:
            continue
        if not isinstance(d, dict) or not d.get("id"):
            continue
        host = host_of(str(d.get("url") or ""))
        has_manual = bool(d.get("manual"))
        steps = d.get("steps") or []
        for st in steps if isinstance(steps, list) else []:
            if isinstance(st, dict) and "manual" in st:
                has_manual = True
        out.append({
            "id": str(d["id"]), "host": host, "env": env_of(host),
            "path": str(p), "verify": verify_block(d),
            "manual": has_manual, "url": str(d.get("url") or ""),
            "raw": p.read_text(errors="replace"),
        })
    return out


SOCIAL = {"discord.com", "discord.gg", "x.com", "twitter.com", "t.me", "telegram.me",
          "youtube.com", "medium.com", "github.com", "gitbook.io", "notion.so", "linktr.ee"}


def match_template(links: list, templates: list[dict]) -> dict | None:
    """Cocokkan per LINK, bukan per template.

    BUG NYATA (3 Des, kartu #19): loop lama menaruh template di luar, jadi template
    pertama yang cocok ke SALAH SATU link menang. Kartu Site 28 punya link discord
    di urutan awal → cocok ke `discord-role` (host discord.com) walau link utamanya
    testnet.site-c.example. Sekarang: link non-sosial dicoba lebih dulu, dan yang
    menang adalah template yang cocok dengan link UTAMA itu.
    """
    hosts = [h for h in (host_of(u) for u in links if isinstance(u, str)) if h]
    if not hosts:
        return None
    primary = [h for h in hosts if not any(h == s or h.endswith("." + s) for s in SOCIAL)]
    for ch in (primary or hosts):
        for tpl in templates:
            th = tpl["host"]
            if not th:
                continue
            if (ch == th or ch.endswith("." + th)) and env_of(ch) == tpl["env"]:
                return tpl
    return None


ONCHAIN_STEPS = {"tx", "deploy", "faucet"}  # `sign` = personal_sign (SIWE), bukan TX saldo


def is_onchain(tpl: dict) -> bool:
    """Quest menyentuh balance/chain kalau template punya step on-chain atau kunci `chain:`.

    Gate mainnet hanya boleh menahan quest yang PAKAI saldo mainnet (tx/deploy/
    faucet/sign, atau chain:). Quest form/social/waitlist tanpa chain TIDAK pernah
    menyentuh balance → tidak digate. Ini penegakan ulang keputusan operator 7 Des:
    "Gate mainnet hanya untuk TX yang menggunakan saldo atau balance mainnet."
    """
    steps = re.findall(r"^\s*-\s*([a-z_]+)\s*:", tpl.get("raw", ""), re.M)
    # `chain:` TOP-LEVEL saja (kolom 0). `wallet: {chain: x}` = pilihan chain
    # koneksi, bukan transaksi — bug 7 Des: regex `^\s*chain` ikut menangkapnya
    # sehingga template wallet-only (Mullis) diblokir sebagai on-chain mainnet.
    return bool(set(steps) & ONCHAIN_STEPS) or bool(
        re.search(r"^chain\s*:", tpl.get("raw", ""), re.M)
    )


def check_mainnet(tpl: dict, allow_main: bool) -> tuple[bool, str]:
    """Gate mainnet: hanya TX yang memakai saldo mainnet (tx/deploy/faucet/chain:).

    Form/social/waitlist/points di domain mainnet TIDAK digate (keputusan operator
    7 Des). `sign` (personal_sign / SIWE) TIDAK digate: pesan, bukan TX saldo.
    """
    if tpl.get("env") != "mainnet":
        return True, "bukan mainnet"
    if not is_onchain(tpl):
        return True, "mainnet non-chain (form/social/points) — tidak menyentuh saldo"
    if allow_main:
        return True, "mainnet on-chain diizinkan (allow_mainnet=1)"
    return False, "quest on-chain mainnet diblokir (allow_mainnet=false)"


# ---------- cek individual ----------
# Template "lihat halaman" (goto/assert/screenshot) lolos 4 cek struktural tapi zero aksi:
# run pertama langsung `verified:claimed` hanya karena teks halaman memuat done_marker.
# Itu kartu palsu selesai — persis kelas bug yang gerbang ini ada untuk mencegah.
# `click_optional` SENGAJA tidak di sini: klik opsional = halaman boleh tidak punya
# tombolnya, jadi template bisa "lulus" tanpa satu pun aksi nyata (bug #191 Litva).
# Aksi wajib harus non-opsional; click_optional tetap sah sebagai step pendukung.
ACTION_VERBS = {"click", "click_topmost", "accept_terms", "dismiss_overlays",
                "fill", "form", "wallet", "switch", "follow",
                "like", "retweet", "post", "join", "react", "type", "press", "select",
                "eval", "faucet", "tx", "deploy", "checkin", "upload", "sign", "api",
                "if_text"}


def custom_verbs() -> set[str]:
    """Custom step (~/.airdrop-agent/steps/*.py) juga aksi nyata.

    Quest yang kerjaannya lewat SDK/HTTP (ASCI: wallet+deploy+send via node SDK)
    nol punya verb bawaan — dulu divonis "bukan quest" padahal step custom-nya
    yang mengerjakan seluruh task.
    """
    d = Path(os.environ.get("HAT_AA_HOME") or (Path.home() / ".airdrop-agent")) / "steps"
    return {p.stem for p in d.glob("*.py") if not p.stem.startswith("_")} if d.is_dir() else set()


def check_action(tpl: dict) -> tuple[bool, str]:
    steps = re.findall(r"^\s*-\s*([a-z_]+)\s*:", tpl.get("raw", ""), re.M)
    acts = sorted(set(steps) & (ACTION_VERBS | custom_verbs()))
    if not acts:
        if "click_optional" in steps:
            return False, "template hanya klik opsional (nol aksi wajib) — bukan quest"
        return False, "template tanpa aksi (hanya goto/assert/screenshot) — bukan quest"
    return True, "aksi: " + ", ".join(acts[:4])

DURABLE_VERBS = {"tx", "deploy", "sign", "faucet"}


def check_durability(tpl: dict) -> tuple[bool, str]:
    """Wallet-connect dianggap durabel kalau ada bukti yang BERTAHAN di halaman baru.

    Tiga jalur sah:
      a) ada aksi on-chain/tanda tangan (tx/deploy/sign/faucet) — state di chain;
      b) template ber-navigasi ULANG setelah `wallet:` — verify jalan di halaman
         baru, jadi "masih login setelah reload" benar-benar diuji (kasus Numera #20:
         login client-side wagmi, nol cookie, durabel setelah provider mengingat
         izin per-origin);
      c) penulis menyatakan sadar lewat `allow_non_durable: true`.

    Tanpa salah satunya, pill wallet di sesi yang sama cuma memori — persis run
    palsu yang membuat #20 dicap selesai padahal logout saat reload.
    """
    raw = tpl.get("raw", "")
    steps = re.findall(r"^\s*-\s*([a-z_]+)\s*:", raw, re.M)
    if "wallet" not in steps:
        return True, "tanpa wallet"
    durable = sorted(set(steps) & DURABLE_VERBS)
    if durable:
        return True, "durable: " + ", ".join(durable)
    after = steps[steps.index("wallet") + 1:]
    if "goto" in after:
        return True, "durable: reload-check setelah wallet"
    if re.search(r"^\s*allow_non_durable:\s*true\s*$", raw, re.M | re.I):
        return True, "non-durable diizinkan eksplisit"
    return False, "hanya connect wallet — status hilang setelah reload (tidak durabel)"


TERMINAL_MARKERS = (
    "whitelist is closed", "registration is closed", "registrations are closed",
    "registration closed", "mint has ended", "mint ended", "airdrop has ended",
    "campaign has ended", "no longer accepting", "applications are closed",
)


def check_page(url: str) -> tuple[bool, str]:
    if not url:
        return False, "kartu tanpa link"
    # URL kartu datang dari link channel (tidak dipercaya) → blok target internal.
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from hat_common import url_public

        ok_url, why = url_public(url)
    except Exception as exc:  # noqa: BLE001 — guard hilang = jangan buka halaman
        return False, f"guard URL tidak tersedia ({type(exc).__name__})"
    if not ok_url:
        return False, f"URL ditolak: {why}"
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,*/*"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            code = r.status
            body = r.read(4000).decode("utf-8", "replace").lower()
    except urllib.error.HTTPError as e:
        return (False, f"HTTP {e.code}") if e.code >= 400 else (True, f"HTTP {e.code}")
    except Exception as exc:
        return False, f"gagal buka: {type(exc).__name__}"
    if code >= 400:
        return False, f"HTTP {code}"
    if "just a moment" in body or "cf-challenge" in body or "enable javascript and cookies" in body:
        return False, "challenge Cloudflare/JS"
    # Halaman terminal (Uncommonz 8 Des: form hilang, "The whitelist is closed").
    # Dulu prestate 'blocked' dianggap wajar → template mati tetap lolos `ready`.
    for m in TERMINAL_MARKERS:
        if m in body:
            return False, f"halaman terminal: \"{m}\" — form sudah ditutup"
    return True, f"HTTP {code}"


def check_template_ok(quest_id: str, tpl: dict) -> tuple[bool, str]:
    if not tpl.get("verify"):
        return False, "template tanpa blok verify:"
    if tpl.get("manual"):
        return False, "template punya langkah manual: (harus dikerjakan manusia)"
    if not Path(AA_BIN).exists():
        return False, "aa tidak ada"
    try:
        p = subprocess.run([AA_BIN, "quest", "validate", quest_id],
                           capture_output=True, text=True, timeout=90)
    except Exception as exc:
        return False, f"aa error: {type(exc).__name__}"
    if p.returncode != 0 and "quest not found" in (p.stdout + p.stderr):
        # File YAML hidup tapi belum masuk cache DB aa — import lalu ulangi sekali.
        subprocess.run([AA_BIN, "quest", "import", str(tpl.get("path", ""))],
                       capture_output=True, text=True, timeout=120)
        p = subprocess.run([AA_BIN, "quest", "validate", quest_id],
                           capture_output=True, text=True, timeout=90)
    if p.returncode != 0:
        tail = (p.stderr or p.stdout or "").strip().splitlines()
        return False, f"aa exit {p.returncode}: {(tail[-1] if tail else '')[:120]}"
    return True, "aa quest validate ok"


def check_identity(tpl: dict, label: str = "") -> tuple[bool, str]:
    needs_wallet = bool(re.search(r"^\s*-\s*wallet:|wallet:\s*\w", tpl.get("raw", ""), re.M))
    if not needs_wallet:
        return True, "tanpa wallet"
    if not Path(WM_BIN).exists():
        return False, "wrapper wallet tidak ada"
    # Label di keystore CASE-SENSITIVE ("Executor1", bukan "executor1") — percobaan
    # pertama pakai label dari settings, lalu varian kapitalnya, baru menyerah.
    tries = [label or WM_LABEL, (label or WM_LABEL).capitalize(), (label or WM_LABEL).upper()]
    seen, last = set(), ""
    for lab in tries:
        if lab in seen:
            continue
        seen.add(lab)
        try:
            p = subprocess.run([WM_BIN, "address", lab], capture_output=True, text=True, timeout=30)
        except Exception as exc:
            return False, f"wallet error: {type(exc).__name__}"
        if p.returncode == 0:
            return True, f"wallet {lab} ok"
        last = f"wallet {lab} gagal (exit {p.returncode})"
    return False, last


# ---------- chain & prestate (pembelajaran 5 kartu, 7 Des) ----------
POLICY = Path(os.environ.get("HAT_AA_HOME", str(HOME / ".airdrop-agent"))) / "policy.yaml"
AA_PY = os.environ.get("HAT_AA_PY", str(Path("python3")))
PRESTATE_BIN = Path(os.environ.get("HAT_PRESTATE_BIN",
                                   str(Path(__file__).resolve().parent / "hat-prestate.py")))
CHAIN_STEPS = {"tx", "deploy", "faucet"}
CHAIN_MAP = Path(os.environ.get("HAT_AA_HOME", str(HOME / ".airdrop-agent"))) / "chain_map.json"


def resolve_auto_chain(url: str) -> str:
    """Mirror aa `_chain_auto`: host → chain_map.json, tanpa entri = sepolia (testnet)."""
    try:
        mapping = json.loads(CHAIN_MAP.read_text())
    except Exception:  # noqa: BLE001
        mapping = {}
    host = (urlparse(url).hostname or "").lower()
    return str(mapping.get(host) or "").strip() or "sepolia"



def policy_chains() -> dict:
    """chain → testnet flag, dibaca dari policy RUNTIME (bukan hardcode)."""
    try:
        import yaml  # noqa: PLC0415
        cfg = yaml.safe_load(POLICY.read_text()) or {}
        return {str(k): bool((v or {}).get("testnet")) for k, v in (cfg.get("chains") or {}).items()}
    except Exception:  # noqa: BLE001 — policy tak terbaca = daftar kosong
        return {}


def check_chain(tpl: dict, allowed: dict, allow_main: bool) -> tuple[bool, str]:
    """`chain:` wajib dikenal policy; tx/deploy/faucet wajib chain eksplisit.

    Litva 4 Des: `aa quest validate` bilang "valid, errors:[]", runtime exit 3
    "chain '<x>' tidak dikenal". Cek ini menutupnya sebelum antrean.
    """
    steps = re.findall(r"^\s*-\s*([a-z_]+)\s*:", tpl.get("raw", ""), re.M)
    needs = bool(set(steps) & CHAIN_STEPS)
    m = re.search(r"^chain\s*:\s*([^\s#]+)", tpl.get("raw", ""), re.M)
    if not m:
        if needs:
            return False, "step on-chain tanpa chain eksplisit (ambigu: default sepolia)"
        return True, "tanpa chain"
    c = m.group(1).strip().strip("\"'")
    if c.lower() == "auto":
        # aa me-resolve via chain_map (fallback sepolia testnet) — bukan mainnet.
        c = resolve_auto_chain(tpl.get("url") or "")
        if c not in allowed:
            return False, f"chain auto → '{c}' tidak ada di policy"
        if not allowed[c] and not allow_main:
            return False, f"chain auto → '{c}' mainnet (allow_mainnet=false)"
        return True, f"chain auto → {c} {'testnet' if allowed[c] else 'diizinkan'}"
    if c not in allowed:
        return False, f"chain '{c}' tidak ada di policy"
    if not allowed[c] and not allow_main:
        return False, f"chain '{c}' mainnet (policy testnet=false, allow_mainnet=false)"
    return True, f"chain {c} {'testnet' if allowed[c] else 'mainnet diizinkan'}"


def check_wallet_chain(tpl: dict, allowed: dict) -> tuple[bool, str]:
    """Chain di dalam `wallet:` harus dikenal policy; testnet di domain mainnet = warning.

    Pelajaran 7 Des: prompt builder sudah melarang chain acak, tapi LLM tetap menulis
    `wallet: {chain: litva-testnet}` di situs mainnet. Aturan prompt saja tidak cukup.
    Ini TIDAK memblokir (koneksi wallet tidak membelanjakan saldo) — tapi terlihat.
    """
    raw = tpl.get("raw", "")
    chain = ""
    lines = raw.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"^\s*-\s*wallet:\s*\{(.*)\}", line)
        if m:
            m2 = re.search(r"chain\s*:\s*([^,}\s]+)", m.group(1))
            if m2:
                chain = m2.group(1).strip("'\"")
            break
        if re.match(r"^\s*-\s*wallet:\s*$", line):
            for nxt in lines[i + 1:i + 5]:
                m2 = re.match(r"^\s+chain\s*:\s*([^\s#]+)", nxt)
                if m2:
                    chain = m2.group(1).strip("'\"")
                    break
            break
    if not chain:
        return True, "wallet tanpa chain eksplisit"
    if chain not in allowed:
        return False, f"chain wallet '{chain}' tidak ada di policy"
    if tpl.get("env") == "mainnet" and allowed[chain]:
        return True, f"warning: wallet connect ke '{chain}' (testnet) di situs mainnet — koneksi saja, tanpa dana"
    return True, f"wallet chain {chain}"


def check_prestate(tpl: dict, url: str) -> tuple[bool, str]:
    """verify TIDAK boleh sudah 'verified' di landing, sebelum satu langkah jalan.

    Bukti live 7 Des: `citizenx-wl-check` → verified di landing = kartu bisa
    ditutup tanpa aksi (runner tidak memakai baseline untuk verify.js).
    Infra gagal (timeout/browser) = TIDAK terperiksa, bukan blokir.
    """
    if not Path(AA_PY).exists() or not PRESTATE_BIN.exists():
        return True, "prestate tidak terperiksa (helper tidak ada)"
    env = {**os.environ, "BROWSER_SEPARATE_PROFILES": "1", "BROWSER_HEADLESS": "1"}
    cmd = [AA_PY, str(PRESTATE_BIN), "--template", str(tpl.get("path", "")), "--url", url]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=150, env=env)
    except subprocess.TimeoutExpired:
        return True, "prestate tidak terperiksa (timeout 150s)"
    if p.returncode != 0:
        return True, f"prestate tidak terperiksa (exit {p.returncode})"
    try:
        d = json.loads((p.stdout or "").strip().splitlines()[-1])
    except Exception:  # noqa: BLE001
        return True, "prestate tidak terperiksa (output bukan JSON)"
    st = str(d.get("state") or "").lower()
    term = d.get("terminal") or []
    if term:
        return False, f"halaman terminal: \"{term[0]}\" — form/quest sudah ditutup"
    if st == "verified":
        return False, "verify sudah 'verified' sebelum aksi — template tanpa bukti nyata"
    if st == "failed":
        return True, "prestate blocked (boleh bila gate memang harus dilewati): " + str(d.get("reason") or "")[:80]
    return True, f"prestate {st or 'unknown'} — belum claimed"


# ---------- DB ----------
def set_setting(conn: sqlite3.Connection, key: str, val: str) -> None:
    conn.execute("INSERT INTO settings(key,value) VALUES(?,?) "
                 "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, val))
    conn.commit()


def get_setting(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row[0] if row else None


def release_busy(conn: sqlite3.Connection, card_id: int) -> None:
    raw = get_setting(conn, "validate_busy")
    cur = {}
    try:
        cur = json.loads(raw) if raw else {}
    except Exception:
        cur = {}
    if cur.get("id") not in (None, card_id):
        return  # lock milik kartu lain — jangan disentuh
    set_setting(conn, "validate_busy", json.dumps({"state": "idle"}, ensure_ascii=False))


def log_event(conn: sqlite3.Connection, card: str, detail: str) -> None:
    # kind='validate' DITOLAK CHECK constraint (hanya start/step/done/fail/gate/park/
    # kill/notice) dan dulu ditelan `except: pass` → jejak audit validasi hilang total.
    # Pakai 'gate' (semantiknya memang gate) + prefix di detail; error dijujurkan ke stderr.
    try:
        conn.execute("INSERT INTO exec_events(at,kind,card,detail) VALUES(?,?,?,?)",
                     (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "gate", card, f"validate {detail}"))
        conn.commit()
    except sqlite3.Error as exc:
        print(f"EVENT GAGAL: {exc}", file=sys.stderr)


def self_test() -> int:
    """Buktikan aturan durabilitas bisa GAGAL, bukan cuma selalu hijau."""
    def T(raw: str) -> dict:
        return {"raw": raw}

    cases = [
        ("connect saja (tanpa reload) = TIDAK durabel",
         T("steps:\n  - goto: x\n  - wallet: {connect: true}\n  - screenshot: a\n"), False),
        ("reload setelah wallet = durabel",
         T("steps:\n  - goto: x\n  - wallet: {connect: true}\n  - goto: x\n"), True),
        ("goto SEBELUM wallet tidak dihitung",
         T("steps:\n  - goto: x\n  - wallet: {connect: true}\n"), False),
        ("tx = durabel",
         T("steps:\n  - tx: {}\n  - wallet: {connect: true}\n"), True),
        ("allow_non_durable eksplisit = boleh",
         T("allow_non_durable: true\nsteps:\n  - wallet: {connect: true}\n"), True),
        ("tanpa wallet = tidak relevan",
         T("steps:\n  - click: x\n"), True),
    ]
    ok = True
    for name, tpl, want in cases:
        got, why = check_durability(tpl)
        good = got is want
        ok = ok and good
        print(f"{'PASS' if good else 'FAIL'} self-test: {name} → {got} ({why})")

    # Gate mainnet hanya untuk quest yang memakai saldo mainnet (keputusan operator
    # 7 Des). Uji dua arah: on-chain WAJIB True, form/social WAJIB False — kalau
    # fungsi ini selalu True, semua form mainnet ikut terblokir (bug lama).
    oc_cases = [
        ("tx = on-chain", T("steps:\n  - tx: {}\n"), True),
        ("deploy = on-chain", T("steps:\n  - deploy: {}\n"), True),
        ("faucet = on-chain", T("steps:\n  - faucet: {}\n"), True),
        ("sign (SIWE) = BUKAN on-chain", T("steps:\n  - sign: {}\n"), False),
        ("kunci chain: = on-chain", T("chain: sepolia\nsteps:\n  - click: x\n"), True),
        ("form/click = BUKAN on-chain", T("steps:\n  - goto: x\n  - form: {a: b}\n  - click: c\n"), False),
        ("wallet connect saja = BUKAN on-chain (nol saldo)", T("steps:\n  - wallet: {connect: true}\n"), False),
        ("waitlist = BUKAN on-chain", T("steps:\n  - fill: {email: a@b.c}\n  - click: submit\n"), False),
        ("wallet chain bersarang = BUKAN on-chain", T("steps:\n  - wallet:\n      chain: sepolia\n  - click: x\n"), False),
    ]
    for name, tpl, want in oc_cases:
        got = is_onchain(tpl)
        good = got is want
        ok = ok and good
        print(f"{'PASS' if good else 'FAIL'} self-test mainnet: {name} → {got}")

    # F-08: blok verify dibaca dari key, bukan substring teks.
    vb_cases = [
        ("verify dict = punya blok", {"id": "x", "verify": {"kind": "tx"}}, True),
        ("verify: true = punya blok", {"id": "x", "verify": True}, True),
        ("verify: kosong = dihitung punya blok", {"id": "x", "verify": None}, True),
        ("tanpa verify = TOLAK", {"id": "x", "steps": []}, False),
        ("kata verify: cuma di eval = TOLAK", {"id": "x", "steps": [{"eval": "return 'verify:'"}]}, False),
    ]
    for name, tpl, want in vb_cases:
        got = verify_block(tpl)
        good = got is want
        ok = ok and good
        print(f"{'PASS' if good else 'FAIL'} self-test verify-block: {name} → {got}")

    # Chain: dikenal policy + testnet; tx tanpa chain = tolak (ambigu).
    allowed = {"sepolia": True, "giva-sepolia": True, "bnb": False}
    ch_cases = [
        ("tanpa chain & tanpa tx = OK", T("steps:\n  - click: x\n"), True),
        ("tx tanpa chain = TOLAK", T("steps:\n  - tx: {}\n"), False),
        ("deploy tanpa chain = TOLAK", T("steps:\n  - deploy: {}\n"), False),
        ("chain testnet dikenal = OK", T("chain: sepolia\nsteps:\n  - tx: {}\n"), True),
        ("chain tak dikenal = TOLAK", T("chain: eth-mainnet\nsteps:\n  - tx: {}\n"), False),
        ("chain mainnet + lock = TOLAK", T("chain: bnb\nsteps:\n  - tx: {}\n"), False),
        ("chain: auto → sepolia default = OK", T("chain: auto\nsteps:\n  - tx: {}\n"), True),
    ]
    for name, tpl, want in ch_cases:
        got, why = check_chain(tpl, allowed, allow_main=False)
        good = got is want
        ok = ok and good
        print(f"{'PASS' if good else 'FAIL'} self-test chain: {name} → {got} ({why})")
    got, _ = check_chain(T("chain: bnb\nsteps:\n  - tx: {}\n"), allowed, allow_main=True)
    ok = ok and got is True
    print(f"{'PASS' if got else 'FAIL'} self-test chain: mainnet diizinkan bila allow_mainnet=1 → {got}")

    # Gate mainnet: TX saldo diblokir, form/points lolos; sign ikut diblokir (permit).
    mn_cases = [
        ("mainnet + tx + lock = TOLAK", "mainnet", T("steps:\n  - tx: {}\n"), False, False),
        ("mainnet + form/points = LOLOS", "mainnet", T("steps:\n  - click: Claim\n"), False, True),
        ("mainnet + sign(SIWE) + lock = LOLOS", "mainnet", T("steps:\n  - sign: {}\n"), False, True),
        ("mainnet + tx + allow = LOLOS", "mainnet", T("steps:\n  - tx: {}\n"), True, True),
        ("testnet + tx = LOLOS (mainnet gate tak relevan)", "testnet", T("steps:\n  - tx: {}\n"), False, True),
    ]
    for name, env, raw, allow, want in mn_cases:
        tpl = dict(raw, env=env)
        got, why = check_mainnet(tpl, allow_main=allow)
        good = got is want
        ok = ok and good
        print(f"{'PASS' if good else 'FAIL'} self-test mainnet-gate: {name} → {got} ({why})")

    # Chain di dalam wallet: tak dikenal = TOLAK; testnet di mainnet = warning (lolos).
    wc_cases = [
        ("wallet tanpa chain = OK", "mainnet", T("steps:\n  - wallet: {connect: true}\n"), True),
        ("wallet chain dikenal = OK", "mainnet", T("steps:\n  - wallet:\n      chain: sepolia\n"), True),
        ("wallet chain tak dikenal = TOLAK", "mainnet", T("steps:\n  - wallet:\n      chain: mystery-net\n"), False),
        ("wallet flow chain dikenal = OK", "mainnet", T("steps:\n  - wallet: {connect: true, chain: sepolia}\n"), True),
    ]
    for name, env, tpl, want in wc_cases:
        got, why = check_wallet_chain(dict(tpl, env=env), {"sepolia": True, "bnb": False})
        good = got is want
        ok = ok and good
        print(f"{'PASS' if good else 'FAIL'} self-test wallet-chain: {name} → {got} ({why})")
    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--id", type=int)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--quest-dir", action="store_true", help="cetak QUEST_DIR efektif lalu keluar")
    a = ap.parse_args()
    if a.quest_dir:
        print(QUEST_DIR)
        return 0
    if a.self_test:
        return self_test()
    if not a.id:
        ap.error("--id wajib (atau --self-test)")

    t0 = time.time()
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.execute("PRAGMA busy_timeout=5000")
    try:
        row = conn.execute(
            "SELECT id,name,status,links_json,quest_type FROM opportunities WHERE id=?", (a.id,)
        ).fetchone()
        if not row:
            print(f"kartu {a.id} tidak ada", file=sys.stderr)
            return 2
        cid, name, status, links_json, quest_type = row
        try:
            links = json.loads(links_json or "[]")
        except Exception:
            links = [links_json] if links_json else []
        links = [u for u in links if isinstance(u, str)]

        tpl = match_template(links, load_templates())

        checks: dict[str, dict] = {}
        if not tpl:
            checks["template"] = {"ok": False, "why": "nol template cocok (domain+env)"}
        else:
            checks["template"] = {"ok": True, "why": f"{tpl['id']} ({tpl['env']})"}

        if tpl:
            ok, why = check_template_ok(tpl["id"], tpl)
            checks["template_ok"] = {"ok": ok, "why": why}
            ok, why = check_action(tpl)
            checks["action"] = {"ok": ok, "why": why}
            ok, why = check_durability(tpl)
            checks["durable"] = {"ok": ok, "why": why}
            # Chain harus dikenal policy (exit 3 Litva) + prestate (claimed palsu
            # citizenx 7 Des). Dua cek deterministik, nol LLM.
            allow_main = (get_setting(conn, "allow_mainnet") or "0") == "1"
            ok, why = check_chain(tpl, policy_chains(), allow_main)
            checks["chain"] = {"ok": ok, "why": why}
            ok, why = check_wallet_chain(tpl, policy_chains())
            checks["wallet_chain"] = {"ok": ok, "why": why}
            ok, why = check_prestate(tpl, tpl.get("url") or (links[0] if links else ""))
            checks["prestate"] = {"ok": ok, "why": why}
        else:
            checks["template_ok"] = {"ok": False, "why": "butuh template dulu"}

        ok, why = check_page(links[0] if links else "")
        checks["page"] = {"ok": ok, "why": why}

        if tpl:
            ok, why = check_identity(tpl, (get_setting(conn, 'wm_label') or ''))
            checks["identity"] = {"ok": ok, "why": why}
        else:
            checks["identity"] = {"ok": False, "why": "belum dinilai (tanpa template)"}

        if tpl:
            ok, why = check_mainnet(tpl, (get_setting(conn, "allow_mainnet") or "0") == "1")
            checks["mainnet"] = {"ok": ok, "why": why}

        if not tpl:
            verdict = "no_template"
        elif all(c["ok"] for c in checks.values()):
            verdict = "ready"
        else:
            verdict = "blocked"

        payload = {
            "id": cid, "verdict": verdict, "template": tpl["id"] if tpl else None,
            "checks": checks, "ms": int((time.time() - t0) * 1000),
            "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        set_setting(conn, f"validate:{cid}", json.dumps(payload, ensure_ascii=False))
        release_busy(conn, cid)
        bad = [k for k, v in checks.items() if not v["ok"]]
        log_event(conn, name, f"{verdict}" + (f" — {', '.join(bad)}" if bad else ""))

        if a.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(f"[{cid}] {name} → {verdict} ({payload['ms']} ms)")
            for k, v in checks.items():
                print(f"  {'✓' if v['ok'] else '✗'} {k}: {v['why']}")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
