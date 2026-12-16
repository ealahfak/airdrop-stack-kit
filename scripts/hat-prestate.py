#!/usr/bin/env python3
"""Prestate verifier — run a template's `verify` on the landing page BEFORE any action.

Why: for `verify: {js: ...}` the runner does NOT use a baseline (`before`), so
a template whose JS already returns 'claimed' on the initial page can close
a card without a single successful step. Proven live on 7 Dec: `citizens-wl-check`
→ verified on the landing page.

Used by hat-validate.py as a deterministic check (zero LLM).
Output: one JSON line {"state": "...", "reason": "..."} — state comes from aa.quest.verify.

Usage:
  <aa-venv-python> hat-prestate.py --template <yaml> [--url URL] [--identity LABEL]
"""
import argparse
import asyncio
import json
import os
import sys

AA_SRC = os.environ.get("HAT_AA_SRC", "./vendor/airdrop-agent")
TERMINAL = ("whitelist is closed", "registration is closed", "registrations are closed",
            "registration closed", "mint has ended", "mint ended", "airdrop has ended",
            "campaign has ended", "no longer accepting", "applications are closed")
sys.path.insert(0, AA_SRC)

import yaml  # noqa: E402

from aa.browser.engine import Browser  # noqa: E402
from aa.quest import verify  # noqa: E402


async def run(args) -> dict:
    q = yaml.safe_load(open(args.template, encoding="utf-8")) or {}
    url = args.url or q.get("url")
    async with Browser(args.identity, profile=f"prestate-{str(q.get('id') or 'x')[:14]}",
                       chain="sepolia", headless=True) as b:
        await b.goto(url)
        v = await verify.check(b, q)
        # Page text for "terminal page" detection (form closed). The SPA's initial
        # HTML does not contain this text — the page is rendered by React (Uncommons, 8 Dec).
        try:
            text = (await b.page.evaluate("document.body.innerText")) or ""
        except Exception:  # noqa: BLE001
            text = ""
    low = text.lower()
    terminal = [m for m in TERMINAL if m in low]
    return {"state": v.get("state"), "reason": v.get("reason"),
            "terminal": terminal, "text": text[:400]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--template", required=True)
    ap.add_argument("--url")
    ap.add_argument("--identity", default=os.environ.get("HAT_PRESTATE_IDENTITY", "executor1"))
    a = ap.parse_args()
    try:
        print(json.dumps(asyncio.run(run(a)), ensure_ascii=False))
    except Exception as e:  # noqa: BLE001 — the validator treats this as "not checked"
        print(json.dumps({"state": "error", "reason": f"{type(e).__name__}: {e}"[:200]}, ensure_ascii=False))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
