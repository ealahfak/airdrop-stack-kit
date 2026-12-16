"""Custom step loader — the "custom skill" plug of airdrop-agent.

How to use (one plugin per folder):
  drop `<name>.py` into `~/.airdrop-agent/steps/`. Every file MUST expose:

      async def run(browser, val, ctx) -> dict

  - `browser` = aa Browser (has `.page` Playwright, `.click`, `.fill`, etc.)
  - `val`     = the step value from the YAML (str / dict / list)
  - `ctx`     = context dict: {"identity_id": ..., "quest": ..., "proof": [...]}
  Return a dict (becomes the proof). Minimal example:

      async def run(browser, val, ctx):
          await browser.page.evaluate("document.title")
          return {"echo": val}

The loader is idempotent: files whose step name is already taken (in the registry) are skipped.
A custom step is dispatched in `runner.py` before the `unhandled step` fallback.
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
        # F-04 (audit 14 Dec): `exec_module` used to sit here → EVERY call to
        # `known()` (including `aa quest validate`) executed code in
        # ~/.airdrop-agent/steps/*.py. The `PWNED_AT_VALIDATE` proof artifact showed
        # exactly that. The scan now only reads the AST; the module loads when the step is used.
        if not _has_async_run(f):
            log.warning("step %s: file %s does not expose async def run(browser, val, ctx)",
                        name, f.name)
            continue
        _CACHE[name] = {"fn": None, "file": f}
        log.info("custom step registered (lazy): %s (%s)", name, f.name)
    _HAS_SCAN = True
    return _CACHE


def _has_async_run(f: Path) -> bool:
    """True when the file defines a top-level `async def run(...)`. Zero execution."""
    try:
        tree = ast.parse(f.read_text(errors="replace"))
    except (SyntaxError, OSError) as e:
        log.warning("step %s: AST unreadable (%s)", f.stem, type(e).__name__)
        return False
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "run":
            return isinstance(node, ast.AsyncFunctionDef)
    return False


def _load(name: str, entry: dict) -> dict:
    """Load a custom step module once. Only called when the step actually runs."""
    if entry.get("fn") is not None:
        return entry
    f = entry["file"]
    spec = importlib.util.spec_from_file_location(f"aa_custom_step_{name}", f)
    if not spec or not spec.loader:
        raise RuntimeError(f"step {name}: module cannot be loaded")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    fn = getattr(mod, "run", None)
    if not callable(fn) or not inspect.iscoroutinefunction(fn):
        raise RuntimeError(f"step {name}: does not expose async def run")
    entry["fn"] = fn
    return entry


def known() -> set[str]:
    return set(load_all())


async def dispatch(step: str, val, browser, identity_id: str, q: dict, proof: list) -> dict | None:
    """Run a custom step. Returns None when it is not a custom step (not an error)."""
    entry = load_all().get(step)
    if not entry:
        return None
    try:
        entry = _load(step, entry)
    except Exception as e:  # noqa: BLE001
        log.warning("step %s failed to load: %s", step, e)
        return None
    # project workspace (from hat-exec) — a custom step keeps its code here
    ctx = {"identity_id": identity_id, "quest": q, "proof": proof,
           "workspace": os.environ.get("HAT_WORKSPACE") or ""}
    try:
        out = await entry["fn"](browser, val, ctx)
        if not isinstance(out, dict):
            out = {"result": out}
        out.setdefault("custom", step)
        return out
    except Exception as e:  # noqa: BLE001
        log.exception("custom step %s failed at runtime", step)
        raise
