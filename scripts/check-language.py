#!/usr/bin/env python3
"""Guard: comments in shipped code must be English.

Run from the repo root (`./scripts/check-language.sh` wraps it). Scans comment lines only
(`#`, `//`, `/*`) across `scripts/`, `agent/aa/` and `src/`, and fails when Indonesian
function words appear. Strings are NOT scanned: data matchers, LLM prompts and wire values
legitimately keep their original language, and they live in code, not comments.

Allowlist: files whose comments quote Indonesian input on purpose (bug notes showing the page
text that triggered a fix). Keep the list short and justified per entry.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCAN_DIRS = ("scripts", "agent/aa", "src")
SUFFIXES = {".py", ".sh", ".ts", ".tsx"}

# Comments that quote the Indonesian page/chat text that caused a bug, or that sit inside
# product text (LLM prompt bodies, persona lines) where the language IS the behaviour.
ALLOW = {
    "src/lib/screen.ts",          # quotes channel text that triggered each screener fix
    "scripts/hat-build-template.py",  # LLM prompt body + in-page JS snippet kept as-is
    "scripts/hat-screen-llm.py",  # LLM rescue prompt body
    "scripts/hat-lesson.py",      # lesson prompt block injected into the builder
    "agent/aa/humanize.py",       # Indonesian persona data (product behaviour)
}

WORDS = re.compile(
    r"\b(yang|untuk|dengan|tidak|belum|sudah|jangan|harus|kalau|dari|kami|jika|bisa|agar|"
    r"oleh|pada|dalam|adalah|masih|tersebut|secara|tetapi|karena|supaya|hanya|juga|atau|dan)\b",
    re.I,
)
COMMENT = re.compile(r"^\s*(#|//|/\*|\*)")


def comment_lines(path: Path):
    try:
        text = path.read_text(errors="ignore")
    except OSError:
        return
    for n, line in enumerate(text.splitlines(), 1):
        if COMMENT.match(line):
            yield n, line


def main() -> int:
    hits = []
    for d in SCAN_DIRS:
        for f in (ROOT / d).rglob("*"):
            if not f.is_file() or f.suffix not in SUFFIXES:
                continue
            rel = f.relative_to(ROOT).as_posix()
            if rel in ALLOW or "__pycache__" in rel:
                continue
            for n, line in comment_lines(f):
                if WORDS.search(line):
                    hits.append(f"{rel}:{n}: {line.strip()[:110]}")
    if hits:
        print("Indonesian text found in code comments (translate them):")
        for h in hits[:40]:
            print("  " + h)
        print(f"\n{len(hits)} line(s) — see scripts/check-language.py ALLOW for justified exceptions.")
        return 1
    print("language check OK — every code comment is English")
    return 0


if __name__ == "__main__":
    sys.exit(main())
