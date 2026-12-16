"""Custom step loader — "custom skill"-nya airdrop-agent.

Cara pakai (pola plugin per folder):
  drop `<nama>.py` ke `~/.airdrop-agent/steps/`. Setiap file WAJIB expose:

      async def run(browser, val, ctx) -> dict

  - `browser` = aa Browser (punya `.page` Playwright, `.click`, `.fill`, dst)
  - `val`     = nilai step dari YAML (str / dict / list)
  - `ctx`     = dict konteks: {"identity_id": ..., "quest": ..., "proof": [...]}
  Return dict (jadi proof). Contoh minimal:

      async def run(browser, val, ctx):
          await browser.page.evaluate("document.title")
          return {"echo": val}

Loader idempoten: fiile yang nama step-nya sudah dipakai (registry) di-skip. Step
custom dipanggil di `runner.py` sebelum fallback `unhandled step`.
"""
from __future__ import annotations

import ast
import importlib.util
import inspect
import os
from pathlib import Path

from .. import config
from ..log import get_logger

log = get_logger("step-loader")

_CACHE: dict[str, dict] = {}
_HAS_SCAN = False


def steps_dir() -> Path:
    return config.HOME / "steps"


def load_all() -> dict[str, dict]:
    """Scan folder steps/, return {step_name: {'fn': ..., 'file': Path}}. Idempoten."""
    global _CACHE, _HAS_SCAN
    if _HAS_SCAN:
        return _CACHE
    d = steps_dir()
    if not d.exists():
        _HAS_SCAN = True
        return _CACHE
    for f in sorted(d.glob("*.py")):
        name = f.stem
        if name in _CACHE:
            continue
        # F-04 (audit 14 Des): dulu `exec_module` di sini → SETIAP pemanggilan
        # `known()` (termasuk `aa quest validate`) mengeksekusi kode di
        # ~/.airdrop-agent/steps/*.py. Artefak bukti `PWNED_AT_VALIDATE` membuktikan
        # itu. Sekarang scan hanya membaca AST; modul dimuat saat step dipakai.
        if not _has_async_run(f):
            log.warning("step %s: file %s tidak expose async def run(browser, val, ctx)",
                        name, f.name)
            continue
        _CACHE[name] = {"fn": None, "file": f}
        log.info("custom step terdaftar (lazy): %s (%s)", name, f.name)
    _HAS_SCAN = True
    return _CACHE


def _has_async_run(f: Path) -> bool:
    """True kalau file mendefinisikan `async def run(...)` top-level. Nol eksekusi."""
    try:
        tree = ast.parse(f.read_text(errors="replace"))
    except (SyntaxError, OSError) as e:
        log.warning("step %s: AST gagal dibaca (%s)", f.stem, type(e).__name__)
        return False
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "run":
            return isinstance(node, ast.AsyncFunctionDef)
    return False


def _load(name: str, entry: dict) -> dict:
    """Muat modul custom step sekali. Hanya dipanggil saat step dieksekusi."""
    if entry.get("fn") is not None:
        return entry
    f = entry["file"]
    spec = importlib.util.spec_from_file_location(f"aa_custom_step_{name}", f)
    if not spec or not spec.loader:
        raise RuntimeError(f"step {name}: modul tidak bisa dimuat")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    fn = getattr(mod, "run", None)
    if not callable(fn) or not inspect.iscoroutinefunction(fn):
        raise RuntimeError(f"step {name}: tidak expose async def run")
    entry["fn"] = fn
    return entry


def known() -> set[str]:
    return set(load_all())


async def dispatch(step: str, val, browser, identity_id: str, q: dict, proof: list) -> dict | None:
    """Jalankan step custom. Return None kalau bukan step custom (bukan error)."""
    entry = load_all().get(step)
    if not entry:
        return None
    try:
        entry = _load(step, entry)
    except Exception as e:  # noqa: BLE001
        log.warning("step %s gagal dimuat: %s", step, e)
        return None
    # workspace project (dari hat-exec) — custom step taruh kodenya di sini
    ctx = {"identity_id": identity_id, "quest": q, "proof": proof,
           "workspace": os.environ.get("HAT_WORKSPACE") or ""}
    try:
        out = await entry["fn"](browser, val, ctx)
        if not isinstance(out, dict):
            out = {"result": out}
        out.setdefault("custom", step)
        return out
    except Exception as e:  # noqa: BLE001
        log.exception("custom step %s gagal runtime", step)
        raise
