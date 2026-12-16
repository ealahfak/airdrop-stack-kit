#!/usr/bin/env python3
"""Prestate verifier — jalankan `verify` template di halaman landing SEBELUM aksi.

Kenapa: untuk `verify: {js: ...}` runner TIDAK memakai baseline (`before`), jadi
template yang JS-nya sudah mengembalikan 'claimed' di halaman awal bisa menutup
kartu tanpa satu langkah pun berhasil. Terbukti live 7 Des: `citizens-wl-check`
→ verified di landing.

Dipakai hat-validate.py sebagai cek deterministik (nol LLM).
Output: satu baris JSON {"state": "...", "reason": "..."} — state dari aa.quest.verify.

Pakai:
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
        # Teks halaman untuk deteksi "halaman terminal" (form ditutup). HTML awal
        # SPA tidak memuat teks ini — halaman dirender React (Uncommons 8 Des).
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
    except Exception as e:  # noqa: BLE001 — validator memperlakukan ini "tidak terperiksa"
        print(json.dumps({"state": "error", "reason": f"{type(e).__name__}: {e}"[:200]}, ensure_ascii=False))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
