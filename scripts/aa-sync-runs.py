#!/usr/bin/env python3
"""aa-sync-runs.py — F5: sinkron hasil AUTO (aa autopilot tick) → kartu tracker.

Hanya hasil yang TERVERIFIKASI yang menutup kartu (keputusan 0b #9 + rancangan
A2): aa runs status='done' (verified) saja. `unverified`/`blocked`/`failed`
TIDAK membuat kartu — biarkan aa_sync ter-parkir, operator ACC/catat manual.

Reuse (A3): import writer dari hat-exec.py (ensure_workspace/copy_proof/
close_project_if_one_shot/_slugify) — TIDAK menulis ulang jalur kartu.

Dibaca:
  - aa state.sqlite3: runs (baru, status='done')
  - tracker airdrop.db: opportunities + aa_sync (opp_id via aa_quest_id)
Ditulis:
  - opportunities.status='done' + proof_json (via=auto, verdict=verified)
  - aa_sync.status='done'  (guard: sekali sync per run)
  - projects row + workspace (ensure_workspace) UIT
Silent kalau nol sinkronisasi (cron aa-autopilot.sh tidak riuh).
"""
import json
import os
import sqlite3
import sys

HOME = os.environ.get("HOME", "/home/user")
AA_STATE = os.environ.get("AA_STATE", f"{os.environ.get('HAT_AA_HOME') or HOME + '/.airdrop-agent'}/data/state.sqlite3")
TRACKER_DB = os.environ.get("HAT_DB", f"data/airdrop.db")
HAT_EXEC = os.environ.get("HAT_EXEC", f"scripts/hat-exec.py")

# hati-hati: hat-exec.py = nama file ber-dash → tidak bisa `import hat_exec`.
# Load via importlib (writer bersama — sumber kebenaran; jangan eksekusi main()).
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
        # P4 (7 Des): tidak lagi radar-% saja — SEMUA run VERIFIED yang ter-link ke
        # kartu (lewat aa_sync) disapu. Kartu yang sudah ditutup semi (hat-exec tulis
        # aa_sync status='done_attached') dilewati (status done_attached → skip di bawah).
        # Jendela 48 jam: run lama (numera/litva/vantis sebelum autopilot) tidak disapu.
        done = state.execute(
            "SELECT id, quest_id, identity_id, proof, ended_at FROM runs "
            "WHERE status='done' "
            "AND ended_at >= datetime('now', '-48 hours') ORDER BY id ASC"
        ).fetchall()
        state.close()
    except Exception as e:
        print(f"⚠️ aa-sync: baca aa state gagal: {e}")
        return 1

    synced = 0
    seen = 0
    for run in done:
        seen += 1
        # quest id → opp. Dua rute: (a) aa_sync.aa_quest_id = quest_id langsung;
        # (b) fallback: quest_id → url (dari aa quests) → aa_sync.aa_quest_id = url
        # (kartu radar lama ditulis F2 versi lama dengan kunci=url).
        qid = run["quest_id"]
        sync_key = qid  # kunci aa_sync yang benar (quest_id atau url — path B)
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
        # guard: sudah pernah di-sync (idempoten) — pakai sync_key (path B = url)
        was = db.execute("SELECT status FROM aa_sync WHERE aa_quest_id=?", (sync_key,)).fetchone()
        if was and was[0] == "done":
            continue
        if was and was[0] == "done_attached":
            continue
        # proof dari run aa → verdict nyata
        proof_txt = run["proof"] or "[]"
        try:
            proof = json.loads(proof_txt) if isinstance(proof_txt, str) else []
        except Exception:
            proof = []
        # konfirmasi verified: proof berisi verify.state == verified (bukan asumsi)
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

        # makai writer hat-exec: project row + folder hanya saat benar sukses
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
        # Bug #2 (7 Des): path B (kunci row = url) — tutup row url juga, bukan
        # cuma quest_id, biar idempoten murni (row url tetap 'mapped' kalau tidak).
        if sync_key != qid:
            db.execute(
                "UPDATE aa_sync SET status='done_attached', updated_at=? WHERE aa_quest_id=?",
                (H.now_iso(), qid),
            )
        closed, why = H.close_project_if_one_shot(db, project_id)
        if closed and project_id:
            db.execute("UPDATE projects SET status='done', updated_at=? WHERE id=?", (H.now_iso(), project_id))
        db.commit()
        print(f"✅ aa-sync: kartu #{card_id} {card_name} → done (run {run['id']}, {run['quest_id']}){', project ditutup' if closed else ''}")
        synced += 1

    if seen == 0:
        print("aa-sync: nol run done dalam window 48 jam")
        return 0  # nol run done baru — sunyi
    print(f"aa-sync: {synced} kartu disinkron dari {seen} run done")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        print(f"⚠️ aa-sync-runs: {type(e).__name__}: {e}")
        sys.exit(1)
