#!/usr/bin/python3
"""F3 — LLM enrichment lane (sisi agent). Flag dari tracker DB (Setelan → LLM).
Enrich kartu tier S/A yang belum punya enrichment: fact-check klaim via provider Hermes.
Plus opsi D: enrichment PROJECT garapan (kolom projects.enrichment) dari bukti lokal.
Gagal = fail-open (kartu tetap utuh); streak fail >=10 (breaker) = skip sampai reset manual.
Output kosong = sehat sunyi (no-agent cron).

MERGE 30 Nov 2026: dulu ada DUA file — live `hat-enrich.py` (kartu saja, +mark
job_ok) dan repo `enrich.py` (kartu + project, tanpa mark). Fitur opsi D lahir
tidak jalan karena cron menjalankan versi live. Sekarang satu file: mark job_ok
DARI live + blok project DARI repo. Repo scripts/hat-enrich.py = salinan file ini.

CHAIN 2 Des 2026 (audit F3): lane ini dulu punya daftar provider SENDIRI
(provider-b→provider-a, urutan diukur 30 Nov) dan MENGABAIKAN setting `llm_provider` —
jadi pilihan provider di UI mati untuk enrich, sementara hat-eval/missions/research/
updates semuanya memakai provider_chain.py. Sekarang enrich ikut chain yang sama.
Tiga cacat lain yang ditutup bersamaan:
  (1) jawaban "semua unknown" dulu MENGHENTIKAN pencarian dan mengunci item setelah
      3 percobaan — padahal model reasoning (grok-4.6, 55-90s) konsisten menjawab
      unknown untuk project yang jelas punya fakta. Sekarang unknown = lanjut ke
      provider berikutnya di run yang sama; hanya kalau SEMUA provider unknown,
      jawaban jujur itu yang disimpan.
  (2) tries tidak punya TTL → item yang pernah gagal 3x terkunci selamanya walau
      model diganti. Sekarang TTL 7 hari + tries di-reset otomatis saat
      provider/model berubah (enrich_chain_sig).
  (3) nol commit per item → run yang dipotong cron/timeout kehilangan semua hasil.
"""
import atexit, json, os, re, socket, sqlite3, sys, time, urllib.error, urllib.request
from datetime import datetime, timezone, timedelta

# HAT_DB = override untuk uji (salinan DB). Tanpa itu selalu DB produksi.
DB = os.environ.get("HAT_DB", "./data/airdrop.db")
BREAKER_KEY = "llm_breaker_fails"
BREAKER_MAX = 10
# Kartu yang sudah pernah di-enrich tapi SEMUA field kosong dulu terkunci selamanya
# (enrichment IS NULL cuma cocok sekali). Sekarang dicoba ulang maks 3x, lalu berhenti
# — dengan TTL, supaya ganti model/provider bisa membuka kunci itu.
ENRICH_MAX_TRIES = 3
ENRICH_TRIES_TTL_DAYS = 7
CHAIN_SIG_KEY = "enrich_chain_sig"
now_iso = datetime.now(timezone.utc).isoformat()

_state = {"ok": False}


def _mark_exit():
    try:
        from hat_common import mark
        mark("enrich", _state["ok"])
    except Exception:
        pass


atexit.register(_mark_exit)
c = sqlite3.connect(DB, timeout=30)
c.row_factory = sqlite3.Row
c.execute("PRAGMA busy_timeout = 30000")   # app menulis bersamaan (WAL) — tunggu, jangan langsung gagal
flag = lambda k: (c.execute("SELECT value FROM settings WHERE key=?", (k,)).fetchone() or [None])[0]

# --- flags (app nol inline LLM — Hermes yang baca & eksekusi, K2) ---
if flag("llm_enabled") != "1":
    _state["ok"] = True
    sys.exit(0)  # sunyi: LLM dimatikan dari UI
if flag("llm_func_enrich") != "1":
    _state["ok"] = True
    sys.exit(0)

# default harus model yang HIDUP di provider (deepseek-flash 404 → breaker trip tiap run)
model = flag("llm_model") or "deepseek-v4.1-flash"
provider_pref = flag("llm_provider") or ""
fails = int(flag(BREAKER_KEY) or 0)
if fails >= BREAKER_MAX:
    print(f"🚨 LLM breaker AKTIF ({fails} fail streak) — enrichment ditahan. Reset manual dari Setelan.")
    sys.exit(1)

# --- chain provider bersama (sama dengan hat-eval/missions/research/updates) ---
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    from provider_chain import build_chain, MODEL_FALLBACK
except Exception as e:  # noqa: BLE001
    print(f"🚨 provider_chain.py tidak bisa dimuat: {type(e).__name__}: {e}")
    sys.exit(1)

CHAIN = build_chain(provider_pref)
if not CHAIN:
    print("🚨 nol provider key di ./.env.local — enrichment tidak bisa jalan")
    sys.exit(1)

# Provider/model berubah (operator ganti di Setelan) → buka kunci tries lama.
# Tanpa ini, item yang sudah 3x "unknown" tidak akan pernah dicoba dengan model baru.
_sig = f"{provider_pref}|{model}"
_prev_sig = flag(CHAIN_SIG_KEY)
if _prev_sig != _sig:
    c.execute("DELETE FROM settings WHERE key LIKE 'enrich_tries:%'")
    c.execute(
        "INSERT INTO settings (key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (CHAIN_SIG_KEY, _sig),
    )
    c.commit()
    if _prev_sig is not None:
        print(f"🔁 provider/model berubah ({_sig}) — kunci tries enrichment di-reset")


def _tries(key: str) -> int:
    """Jumlah percobaan, dengan TTL: hitungan lebih tua dari TTL dianggap 0.

    Format baru 'N|ISO'; format lama (int polos) tetap terbaca.
    """
    raw = (c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone() or [None])[0]
    if not raw:
        return 0
    s = str(raw)
    n_txt, _, ts_txt = s.partition("|")
    try:
        n = int(n_txt)
    except (TypeError, ValueError):
        return 0
    if ts_txt:
        try:
            if datetime.fromisoformat(ts_txt) < datetime.now(timezone.utc) - timedelta(days=ENRICH_TRIES_TTL_DAYS):
                return 0
        except ValueError:
            pass
    return n


def _bump_tries(key: str) -> None:
    c.execute(
        "INSERT INTO settings (key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, f"{_tries(key) + 1}|{now_iso}"),
    )


def _reset_tries(key: str) -> None:
    c.execute("DELETE FROM settings WHERE key=?", (key,))


def _is_fact(v) -> bool:
    """True hanya kalau nilai itu FAKTA, bukan penanda ketidaktahuan.

    Dipakai untuk memutuskan retry: "unknown" disimpan jujur ke DB, tapi
    TIDAK dihitung sebagai hasil — kalau dihitung, tries di-reset tiap run
    dan project dicoba selamanya (bakar token tanpa henti).
    """
    t = str(v or "").strip().lower()
    if t in ("", "null", "…", "..."):
        return False
    # "unknown — notes only show in-app points" BUKAN fakta: itu penjelasan
    # ketidaktahuan. Dulu lolos karena != "unknown" persis -> tries di-reset
    # tiap run -> project diulang tanpa henti.
    return not (t == "unknown" or t.startswith("unknown "))


def _blank_enrichment(raw_json, fields) -> bool:
    """True kalau JSON enrichment ada tapi SEMUA field yang dipakai UI kosong."""
    if not raw_json:
        return True
    try:
        j = json.loads(raw_json)
    except Exception:
        return True
    # Satu definisi "fakta" untuk seluruh skrip: _is_fact. Dulu di sini dipakai
    # perbandingan sendiri yang menganggap "unknown — notes ..." sebagai fakta,
    # sementara _is_fact menganggapnya bukan -> dua fungsi beda pendapat dan
    # project berhenti di tengah antrean.
    return not any(_is_fact(j.get(f)) for f in fields)


CARD_FIELDS = ("funding", "tokenomics", "x_followers")

# kartu S/A yang belum ada enrichment — ATAU pernah diisi tapi kosong semua dan
# percobaannya masih di bawah ENRICH_MAX_TRIES (dulu: terkunci permanen).
_cand = c.execute(
    "SELECT id, name, links_json, body, enrichment FROM opportunities "
    "WHERE tier IN ('S','A') AND status='new' ORDER BY id"
).fetchall()
cards = []
for _r in _cand:
    if _blank_enrichment(_r["enrichment"], CARD_FIELDS) and _tries(f"enrich_tries:{_r['id']}") < ENRICH_MAX_TRIES:
        cards.append(_r)
    if len(cards) >= 3:
        break
# gate "nol yang layak" DIPINDAH ke setelah blok project (dulu: `if not cards: exit`
# di sini bikin enrichment project TIDAK PERNAH jalan kalau semua kartu sudah ke-enrich)

_errs: list[str] = []
_pfail: dict[str, int] = {}   # kegagalan sementara per provider DALAM satu run
_T0 = time.time()
# Anggaran waktu satu run. Provider yang menggantung bikin 5 item = 8+ menit;
# cron 30m jadi 27% duty cycle cuma untuk jawaban "unknown". Item yang belum
# sempat diproses TIDAK dihukum (tries tidak naik) — run berikutnya melanjutkan.
RUN_BUDGET_S = int(os.environ.get("HAT_ENRICH_BUDGET", "300"))

# Timeout per percobaan. 90s dulu bikin run menggantung penuh satu timeout saat
# provider hang; 75s cukup untuk model lambat (provider-a 50-60s) tapi memotong
# model reasoning yang butuh 90s+ untuk jawaban yang isinya cuma "unknown".
LLM_TIMEOUT = 75
_answered_by = ""          # provider/model yang benar-benar menjawab (bukti di output)


def _count(ok: int) -> None:
    """Catat pemakaian. Gagal catat TIDAK boleh mematikan run — DB hidup dipakai
    app (WAL), dan satu lock transien dulu melempar traceback di tengah loop
    sehingga sisa kartu tidak pernah diproses."""
    try:
        c.execute("INSERT INTO usage_daily (day, calls, ok, fail) VALUES (?,1,?,?) "
                  "ON CONFLICT(day) DO UPDATE SET calls=calls+1, ok=ok+?, fail=fail+?",
                  (now_iso[:10], ok, 1 - ok, ok, 1 - ok))
        c.commit()
    except Exception:
        try:
            c.rollback()
        except Exception:
            pass


def _one(base: str, key: str, m: str, prompt: str, system: str):
    """Satu percobaan ke satu provider/model. Return (teks|None, sebab|None)."""
    try:
        body = json.dumps({
            "model": m, "max_tokens": 2000, "temperature": 0,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt[:3000]},
            ],
        }).encode()
        req = urllib.request.Request(base, data=body, headers={
            "Content-Type": "application/json", "Authorization": f"Bearer {key}",
            "User-Agent": "Mozilla/5.0",  # provider ber-WAF nolak python-urllib default
            "Connection": "close",        # edge menggantung keep-alive tanpa ini
        })
        r = urllib.request.urlopen(req, timeout=LLM_TIMEOUT)
        data = json.loads(r.read())
        txt = (data["choices"][0]["message"].get("content") or "").strip()
        # Model reasoning bisa menghabiskan max_tokens untuk berpikir dan
        # mengembalikan content KOSONG dengan HTTP 200 → gagal cepat.
        if not txt:
            raise ValueError("content kosong (reasoning habis di max_tokens)")
        _count(1)
        return txt, None
    except Exception as e:  # noqa: BLE001
        _count(0)
        if isinstance(e, urllib.error.HTTPError):
            reason = f"HTTP {e.code}"
        elif isinstance(e, (TimeoutError, socket.timeout)):
            reason = "timeout"
        else:
            reason = type(e).__name__
        # Sebab dicatat: dulu `except Exception:` telan bisu, jadi breaker
        # naik tanpa ada yang tahu itu timeout, 429, atau JSON rusak.
        _errs.append(f"{base.split('/')[2]}/{m}:{reason}")
        return None, reason


def _transient(reason) -> bool:
    """Gagal yang layak dicoba ulang sekali: 429/5xx. Timeout TIDAK diulang
    (75s x2 = 150s per item cuma untuk satu provider yang menggantung)."""
    return bool(reason) and (reason == "HTTP 429" or reason.startswith("HTTP 5"))


def _model_dead(reason) -> bool:
    """404/400 = nama model tidak dikenal di provider ini (dicabut/diganti).
    Hanya kasus ini yang layak mencoba model cadangan provider yang sama."""
    return reason in ("HTTP 404", "HTTP 400")


def _parse(raw: str):
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except Exception:
        return None


def ask(prompt: str, system: str, fields):
    """Cari jawaban yang punya FAKTA. Return (dict|None, label).

    Urutan: provider terpilih (llm_provider) → fallback chain. Per provider: model
    dari setting dulu, lalu model cadangan provider itu. Provider yang menjawab
    "semua unknown" tidak menghentikan pencarian — lanjut provider berikutnya,
    karena model reasoning sering menjawab unknown untuk project yang jelas
    punya fakta. Kalau SEMUA provider unknown, jawaban jujur pertama yang dipakai.
    """
    global _answered_by
    first_unknown = None
    for name, base, key in CHAIN:
        if _pfail.get(name, 0) >= 2:
            # Provider ini sudah 2x sakit di run ini (timeout/5xx) — mencoba lagi
            # cuma membuang 75s per item. Dilewati sampai run berikutnya.
            _errs.append(f"{name}:dilewati(2x gagal di run ini)")
            continue
        # Cadangan model HANYA untuk provider pilihan operator (dia memilih model
        # itu untuk provider itu). Provider fallback yang 404 = tidak bisa melayani
        # kita → lewati, jangan bakar 75s di model lain yang juga tak ada.
        _fb = [m for m in MODEL_FALLBACK.get(name, []) if m != model][:1] if name == CHAIN[0][0] else []
        models = [model] + _fb
        for idx, m in enumerate(models):
            txt, reason = _one(base, key, m, prompt, system)
            if txt is None and _transient(reason):
                time.sleep(2)
                txt, reason = _one(base, key, m, prompt, system)
            if txt is None:
                if _transient(reason) or reason == "timeout":
                    _pfail[name] = _pfail.get(name, 0) + 1
                # Model mati (404/400) = nama dicabut → coba model cadangan provider
                # yang sama. Selain itu provider-nya yang sedang sakit (timeout/5xx/
                # 429) → jangan buang 45-75s lagi di model cadangan provider itu.
                if idx == 0 and not _model_dead(reason):
                    break
                continue
            j = _parse(txt)
            if j is None:
                _errs.append(f"{name}/{m}:JSON")
                continue
            enr = {k: clean(j.get(k)) for k in fields}
            label = f"{name}/{m}"
            if any(_is_fact(v) for v in enr.values()):
                _answered_by = label
                return enr, label
            if first_unknown is None:
                first_unknown = (enr, label)
            break  # provider ini sudah menjawab (jujur unknown) — lanjut provider berikutnya
    if first_unknown:
        _answered_by = first_unknown[1]
        return first_unknown[0], first_unknown[1]
    return None, None


def clean(v) -> str:
    """Normalisasi nilai LLM. `unknown` DIPERTAHANKAN (bukan dibuang jadi "").

    Dulu `unknown` -> "" sehingga "sudah diriset, hasilnya tidak diketahui"
    tidak bisa dibedakan dari "belum pernah diriset" — dan UI menyembunyikan
    section padahal risetnya sudah jalan. Sekarang nilai jujur disimpan;
    retry tetap jalan karena _blank_enrichment menganggap "unknown" = kosong.
    """
    if not v:
        return ""
    t = str(v).strip()
    if len(t) > 100:
        # potong di batas kata — 100 char mentah bikin UI tampil "… with " / "… di"
        t = t[:100].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"
    if t.endswith("…"):
        # sisa kalimat menggantung ("… with", "… di") tidak informatif — buang
        # kata sambung/akhir yang tak lengkap, sisakan kalimat utuh.
        t = re.sub(r"\s+(with|and|or|the|a|an|di|dan|atau|yang|pada|untuk|dari|ke)$", "", t.rstrip("…")).rstrip(" ,;:") + "…"
    if t.lower() in ("null", "", "…", "..."):
        return ""
    # "unknown — notes only describe ..." -> "unknown". Model sering menempelkan
    # alasan di belakang kata unknown; UI cuma butuh penanda, bukan esai.
    if t.lower().startswith("unknown"):
        return "unknown"
    return t


results, had_fail = [], 0

# --- Fase opsi D: enrichment PROJECT garapan (kolom projects.enrichment) ---
# Ambil maks 2 project active yang belum punya enrichment. Sumber = url project +
# workspace STATE.md/README/NOTES (bukti lokal, bukan karangan). JSON sama shape
# kartu + founder/investor/tge_hint (khas detail /project v1).
PROJ_FIELDS = ("funding", "tokenomics", "founder", "investor", "tge_hint")
projects_todo = [
    _p for _p in c.execute(
        "SELECT id, name, url, workspace, enrichment FROM projects WHERE status='active' ORDER BY id"
    ).fetchall()
    if _blank_enrichment(_p["enrichment"], PROJ_FIELDS)
    and _tries(f"enrich_tries:proj:{_p['id']}") < ENRICH_MAX_TRIES
][:2]
for proj in projects_todo:
    if time.time() - _T0 > RUN_BUDGET_S:
        results.append(f"  ⏱ anggaran {RUN_BUDGET_S}s habis — sisa project dilanjutkan run berikutnya")
        break
    context = ""
    # NOTES.md ikut: banyak workspace lama cuma punya NOTES.md (polyester 29 KB).
    # 800 char/file (dulu 1200) supaya tiga file tetap muat di budget prompt.
    for fname in ("STATE.md", "README.md", "NOTES.md"):
        try:
            context += open(f"{proj['workspace']}/{fname}").read()[:800] + "\n"
        except Exception:
            pass
    if not context.strip():
        # Workspace hilang/kosong = nol bahan. Panggilan LLM cuma menghasilkan
        # "unknown" berbayar, dan tanpa penanda ia diulang tiap run selamanya.
        _bump_tries(f"enrich_tries:proj:{proj['id']}")
        c.commit()
        results.append(f"  • [proj] {proj['name']}: workspace kosong/hilang — dilewati (nol bahan)")
        continue
    prompt = (
        f"Project: {proj['name']}\nURL: {proj['url'] or '(nol)'}\nCatatan kerja:\n{context}\n\n"
        "Riset project crypto ini. Pakai catatan kerja di atas DULU; kalau catatan tipis, "
        "pakai fakta publik yang umum diketahui tentang project ini (nama, URL, domain). "
        "Return STRICT JSON {funding,tokenomics,founder,investor,tge_hint} — tiap field "
        "fakta pendek, atau \"unknown\" kalau benar-benar tak tahu. JANGAN karang angka."
    )
    enr, label = ask(
        prompt,
        system=(
            "You research crypto projects. Return STRICT JSON "
            "{funding,tokenomics,founder,investor,tge_hint}. Use the supplied notes first; "
            "when they are thin, use well-known public facts about the named project/domain. "
            "Each field: a short fact, or \"unknown\" when genuinely unsure. NEVER invent numbers."
        ),
        fields=PROJ_FIELDS,
    )
    if enr is None:
        had_fail += 1
        continue
    # GABUNG, jangan timpa: tiap run hanya menyentuh satu sisi (5 field project
    # vs 3 field kartu). Dulu UPDATE menimpa seluruh JSON, jadi hasil yang
    # sudah didapat run sebelumnya hilang begitu run berikutnya dapat "unknown".
    _prev = {}
    try:
        _prev = json.loads(proj["enrichment"] or "{}") or {}
    except Exception:
        _prev = {}
    for _k, _v in enr.items():
        if _is_fact(_v) or not _is_fact(_prev.get(_k)):
            _prev[_k] = _v
    c.execute("UPDATE projects SET enrichment=? WHERE id=?", (json.dumps(_prev), proj["id"]))
    got = ", ".join(f"{k}={v}" for k, v in enr.items() if _is_fact(v))
    results.append(f"  • [proj] {proj['name']}: {got or 'semua unknown (jujur)'}")
    if got:
        _reset_tries(f"enrich_tries:proj:{proj['id']}")
    else:
        _bump_tries(f"enrich_tries:proj:{proj['id']}")
    c.commit()  # commit per item — run yang dipotong tidak kehilangan hasil

for card in cards:
    if time.time() - _T0 > RUN_BUDGET_S:
        results.append(f"  ⏱ anggaran {RUN_BUDGET_S}s habis — sisa kartu dilanjutkan run berikutnya")
        break
    links = card["links_json"] or "[]"
    prompt = (
        f"Project: {card['name']}\nLinks: {links}\nFinder message:\n{card['body'] or '(kosong)'}\n\n"
        "Kalau pesan finder tipis, pakai fakta publik yang umum diketahui tentang nama/domain project ini. "
        "Angka yang tidak kamu yakini = \"unknown\", jangan dikarang."
    )
    # System prompt KHUSUS kartu: default call_llm bilang "fact from the text",
    # padahal pesan finder memang tipis (cuma link) — akibatnya semua kartu
    # dapat "unknown" padahal projectnya terkenal (Genlayer, OpenSea, TAP/TRAC).
    enr, label = ask(
        prompt,
        system=(
            "You verify crypto airdrop claims. Return STRICT JSON "
            "{funding,tokenomics,x_followers}. Use the finder message first; when it is "
            "thin, use well-known public facts about the named project/domain. Each field: "
            "a short fact, or \"unknown\" when genuinely unsure. NEVER invent numbers."
        ),
        fields=CARD_FIELDS,
    )
    if enr is None:
        had_fail += 1
        continue
    c.execute("UPDATE opportunities SET enrichment=?, updated_at=? WHERE id=?", (json.dumps(enr), now_iso, card["id"]))
    got = ", ".join(f"{k}={v}" for k, v in enr.items() if _is_fact(v))
    results.append(f"  • {card['name']}: {got or 'semua unknown (pesan tak mengandung klaim)'}")
    if got:
        _reset_tries(f"enrich_tries:{card['id']}")
    else:
        _bump_tries(f"enrich_tries:{card['id']}")
    c.commit()  # commit per item

# gate "nol yang layak" — kalau nol kartu DAN nol project, sunyi.
if not cards and not projects_todo:
    c.commit()
    _state["ok"] = True
    sys.exit(0)

# breaker update
new_fails = fails + had_fail if had_fail else 0
c.execute("INSERT INTO settings (key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (BREAKER_KEY, str(new_fails)))
c.commit()
if had_fail and _errs:
    # Sebab wajib terlihat — breaker naik tanpa sebab = tidak bisa didiagnosis.
    from collections import Counter
    ringkas = ", ".join(f"{k}x{v}" for k, v in Counter(_errs).most_common(4))
    print(f"⚠ {had_fail} panggilan gagal: {ringkas}")
if new_fails >= BREAKER_MAX:
    print(f"🚨 LLM breaker TRIP ({new_fails} fail streak) — enrichment mati sampai reset manual. Cek provider.")
    sys.exit(1)
_state["ok"] = True
if results:
    # Label = provider/model yang BENAR-BENAR menjawab, bukan setting yang belum tentu hidup.
    print("🧠 LLM enrichment (" + (_answered_by or model) + "):")
    print("\n".join(results))
