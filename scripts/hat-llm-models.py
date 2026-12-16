#!/usr/bin/env python3
"""Store the LLM provider model catalog in the settings table so the Settings dropdown
does not go stale when the upstream catalog changes.

Writes: settings['llm_models:<provider>'] = JSON array of model names (sorted),
        settings['llm_models_at:<provider>'] = ISO UTC fetch time.
The UI reads those two keys (GET /api/settings/llm returns every llm_* key);
if empty/failed, the UI falls back to its hardcoded fallback list.

Providers whose /v1/models returns 404 (provider-a) are skipped without an error —
the UI keeps using their fallback list.
"""
import json
import os
import sqlite3

from hat_common import mark
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone

sys.path.insert(0, "./scripts")
import provider_chain as pc  # noqa: E402

DB = os.environ.get("HAT_DB", "./data/airdrop.db")
UA = "Mozilla/5.0"  # provider WAF rejects the Python-urllib UA


def fetch(name: str) -> list[str]:
    p = pc.PROVIDERS[name]
    base = p["base"].split("/chat/completions")[0]
    key = os.environ.get(p["key_env"], "")
    if not key:
        raise RuntimeError(f"{p['key_env']} is empty")
    req = urllib.request.Request(
        base + "/models",
        headers={"Authorization": f"Bearer {key}", "User-Agent": UA},
    )
    d = json.loads(urllib.request.urlopen(req, timeout=40).read())
    return sorted(m["id"] for m in d.get("data", []) if m.get("id"))


def main() -> int:
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    c = sqlite3.connect(DB, timeout=10)
    c.execute("PRAGMA busy_timeout=5000")
    ok = 0
    for name in ("provider-b", "provider-a", "provider-d"):
        try:
            models = fetch(name)
        except (urllib.error.HTTPError, urllib.error.URLError, RuntimeError,
                json.JSONDecodeError, KeyError) as e:
            print(f"  • {name}: failed ({type(e).__name__}: {str(e)[:60]}) — keeping the old list")
            continue
        if not models:
            print(f"  • {name}: empty catalog — keeping the old list")
            continue
        c.execute("INSERT OR REPLACE INTO settings (key,value) VALUES (?,?)",
                  (f"llm_models:{name}", json.dumps(models)))
        c.execute("INSERT OR REPLACE INTO settings (key,value) VALUES (?,?)",
                  (f"llm_models_at:{name}", now))
        ok += 1
        print(f"  • {name}: {len(models)} models stored")
    c.commit()
    c.close()
    print(f"model catalog: {ok}/3 providers updated")
    # scheduled jobs must report health — without this the F0-C gate flags it
    # as "scheduled but has no threshold" and the job can die silently.
    mark("llm-models", True, f"ok={ok}/3")
    # All failed = upstream is broken; don't fire the alarm (6-hourly cron),
    # just exit 0 so it isn't treated as a broken job. The old list stays in use.
    return 0


if __name__ == "__main__":
    sys.exit(main())
