#!/usr/bin/env python3
"""aa-sync-runs.py — F5: sync AUTO results (aa autopilot tick) → tracker cards.

Only VERIFIED results close a card (decision 0b #9 + A2 design): aa runs with
status='done' (verified) only. `unverified`/`blocked`/`failed` do NOT create a
card — leave aa_sync parked, the operator ACCs/records it manually.

Reuse (A3): import the writer from hat-exec.py (ensure_workspace/copy_proof/
close_project_if_one_shot/_slugify) — do NOT rewrite the card path.

Reads:
  - aa state.sqlite3: runs (new, status='done')
  - tracker airdrop.db: opportunities + aa_sync (opp_id via aa_quest_id)
Writes:
  - opportunities.status='done' + proof_json (via=auto, verdict=verified)
  - aa_sync.status='done'  (guard: one sync per run)
  - projects row + workspace (ensure_workspace) UIT
Silent when nothing is synced (aa-autopilot.sh cron stays quiet).
"""
import json
import os
import sqlite3
import sys

HOME = os.environ.get("HOME", "/home/user")
AA_STATE = os.environ.get("AA_STATE", f"{os.environ.get('HAT_AA_HOME') or HOME + '/.airdrop-agent'}/data/state.sqlite3")
TRACKER_DB = os.environ.get("HAT_DB", f"data/airdrop.db")
HAT_EXEC = os.environ.get("HAT_EXEC", f"scripts/hat-exec.py")

# careful: hat-exec.py has a dash in the name → can't `import hat_exec`.
# Load via importlib (the shared writer — source of truth; don't run main()).
import importlib.util as _ilu

_spec = _ilu.spec_from_file_location("hat_exec", os.environ.get("HAT_EXEC", f"scripts/hat-exec.py"))
H = _ilu.module_from_spec(_spec)
_spec.loader.exec_module(H)

AA = "aa"


def main() -> int:
    db = sqlite3.connect(TRACKER_DB, timeout=15)
    try:
        state = sqlite3.connect(AA_STATE, timeout=10)
        state.row_factory = sqlite3.Row
        # P4 (7 Dec): no longer radar-% only — EVERY VERIFIED run linked to a card
        # (via aa_sync) is swept. Cards already closed by semi (hat-exec wrote
        # aa_sync status='done_attached') are skipped (done_attached → skip below).
        # 48 hour window: old runs (numera/litva/vantis before autopilot) aren't swept.
        done = state.execute(
            "SELECT id, quest_id, identity_id, proof, ended_at FROM runs "
            "WHERE status='done' "
            "AND ended_at >= datetime('now', '-48 hours') ORDER BY id ASC"
        ).fetchall()
        state.close()
    except Exception as e:
        print(f"⚠️ aa-sync: reading aa state failed: {e}")
        return 1

    synced = 0
    seen = 0
    for run in done:
        seen += 1
        # quest id → opp. Two routes: (a) aa_sync.aa_quest_id = quest_id directly;
        # (b) fallback: quest_id → url (from aa quests) → aa_sync.aa_quest_id = url
        # (old radar cards were written by the old F2 with key=url).
        qid = run["quest_id"]
        sync_key = qid  # the correct aa_sync key (quest_id or url — path B)
        link = db.execute("SELECT opp_id FROM aa_sync WHERE aa_quest_id=?", (qid,)).fetchone()
        if not link:
            qurl = None
            try:
                st2 = sqlite3.connect(AA_STATE, timeout=10)
                qurl = st2.execute("SELECT url FROM quests WHERE id=?", (qid,)).fetchone()
                st2.close()
            except Exception:
                qurl = None
            if qurl and qurl[0]:
                sync_key = qurl[0]
                link = db.execute("SELECT opp_id FROM aa_sync WHERE aa_quest_id=?", (qurl[0],)).fetchone()
        if not link:
            continue
        opp_id = link[0]
        # guard: already synced once (idempotent) — use sync_key (path B = url)
        was = db.execute("SELECT status FROM aa_sync WHERE aa_quest_id=?", (sync_key,)).fetchone()
        if was and was[0] == "done":
            continue
        if was and was[0] == "done_attached":
            continue
        # proof from the aa run → the real verdict
        proof_txt = run["proof"] or "[]"
        try:
            proof = json.loads(proof_txt) if isinstance(proof_txt, str) else []
        except Exception:
            proof = []
        # verified confirmation: the proof carries verify.state == verified (not an assumption)
        verified = any(
            isinstance(p, dict) and isinstance(p.get("verify"), dict)
            and p["verify"].get("state") == "verified"
            for p in proof
        )
        if not verified:
            continue
        card = db.execute("SELECT id, name FROM opportunities WHERE id=?", (opp_id,)).fetchone()
        if not card:
            continue
        card_id, card_name = card[0], card[1]

        # use the hat-exec writer: project row + folder only on real success
        ws_dir, project_id = H.ensure_workspace(db, card_id, card_name)
        evidence = {"via": "auto", "run_id": run["id"], "quest": run["quest_id"],
                    "verdict": "verified", "at": run["ended_at"] or "", "proof": proof_txt[:2000]}
        db.execute(
            "UPDATE opportunities SET status='done', outcome='auto-pilot selesai (verified)', "
            "reward='', proof_json=?, updated_at=? WHERE id=?",
            (json.dumps(evidence, separators=(",", ":")), H.now_iso(), card_id),
        )
        db.execute(
            "UPDATE aa_sync SET status='done_attached', updated_at=? WHERE aa_quest_id=?",
            (H.now_iso(), sync_key),
        )
        # Bug #2 (7 Dec): path B (row key = url) — close the url row too, not
        # just quest_id, so it is truly idempotent (otherwise the url row stays 'mapped').
        if sync_key != qid:
            db.execute(
                "UPDATE aa_sync SET status='done_attached', updated_at=? WHERE aa_quest_id=?",
                (H.now_iso(), qid),
            )
        closed, why = H.close_project_if_one_shot(db, project_id)
        if closed and project_id:
            db.execute("UPDATE projects SET status='done', updated_at=? WHERE id=?", (H.now_iso(), project_id))
        db.commit()
        print(f"✅ aa-sync: card #{card_id} {card_name} → done (run {run['id']}, {run['quest_id']}){', project closed' if closed else ''}")
        synced += 1

    if seen == 0:
        print("aa-sync: zero done runs inside the 48 hour window")
        return 0  # no new done runs — silent
    print(f"aa-sync: {synced} cards synced from {seen} done runs")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        print(f"⚠️ aa-sync-runs: {type(e).__name__}: {e}")
        sys.exit(1)
