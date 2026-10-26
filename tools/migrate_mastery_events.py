"""Copy a scoped backup into a v2 event shadow; never infer duplicate attempts."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sqlite3
import sys
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.domain.learning_evidence import canonical_payload_hash
from backend.domain.mastery_events import MODEL_VERSION, config_hash
from backend.infrastructure.db import Database
from mastery_engine import (
    MASTERY_MIGRATIONS, EngineConfig, MasteryStore, engine_config_payload,
    ingest_event_records, normalize_event_record, positive_id,
)
from tools.migrate_mastery_scope import _digest, _readonly


def _legacy_event(row: dict[str, Any], backup_id: str, app: sqlite3.Connection) -> dict[str, Any]:
    owner = positive_id(row["owner_user_id"], "owner_user_id")
    student_pk = positive_id(row["student_pk"], "student_pk")
    if app.execute("SELECT id FROM students WHERE id=? AND created_by=? AND student_id=?",
                   (student_pk, owner, row["student_id"])).fetchone() is None:
        raise ValueError("identity is absent or mismatched in the paired app backup")
    evidence = json.loads(row["evidence_json"])
    if not isinstance(evidence, dict) or not isinstance(row["skill_id"], str) or not row["skill_id"].strip():
        raise ValueError("invalid legacy skill evidence")
    evidence["skill_tags"] = [row["skill_id"]]
    record = {"owner_user_id": owner, "student_pk": student_pk, "student_id": row["student_id"],
              "event_id": f"legacy:{backup_id}:evidence_chain:{row['id']:020d}", "revision": 1, "expected_revision": 0,
              "timestamp": row["event_time"], "problem_id": row["problem_id"], "source_type": row["source_type"],
              "source_id": row["source_id"], "score": row["score_ratio"], "max_score": 1, "grading_status": "graded",
              "evidence": evidence, "revision_reason": "import of one preserved scoped legacy skill row",
              "provenance": {"score_source": "legacy_score_ratio", "source_row_hash": canonical_payload_hash(row)},
              "_origin": {"backup_id": backup_id, "source_table": "evidence_chain", "old_row_id": row["id"],
                          "observation_kind": "legacy_skill_row", "prior_scope_lineage": "unresolved"}}
    normalize_event_record(record, owner_user_id=owner)
    return record


def migrate_events(source_db: Path, app_db: Path, *, actor_user_id: int, output_db: Path | None = None,
                   apply: bool = False) -> dict[str, Any]:
    source_db, app_db = Path(source_db).resolve(), Path(app_db).resolve()
    actor = positive_id(actor_user_id, "actor_user_id")
    projection_config = EngineConfig()
    projection_hash = config_hash(engine_config_payload(projection_config))
    if output_db is not None:
        output_db = Path(output_db).resolve()
        if output_db in {source_db, app_db}:
            raise ValueError("output must be a separate shadow file")
    if apply and output_db is None:
        raise ValueError("--apply requires an explicit output-db")
    source_hash, app_hash = _digest(source_db), _digest(app_db)
    planned = []
    with _readonly(source_db) as source, _readonly(app_db) as app:
        if app.execute("SELECT id FROM users WHERE id=? AND role='admin'", (actor,)).fetchone() is None:
            raise ValueError("migration actor must be an admin in the paired app backup")
        columns = {row[1] for row in source.execute("PRAGMA table_info(evidence_chain)")}
        if not {"owner_user_id", "student_pk"} <= columns:
            raise ValueError("unscoped history requires the reviewed identity migration first")
        tables = {row[0] for row in source.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "mastery_event_revisions" in tables and source.execute("SELECT COUNT(*) FROM mastery_event_revisions").fetchone()[0]:
            raise ValueError("source already has event data; preserve it with SQLite backup instead of legacy reimport")
        for raw in source.execute("SELECT * FROM evidence_chain ORDER BY id"):
            row = dict(raw)
            try:
                record = _legacy_event(row, source_hash, app)
                reason = "preserved_scoped_skill_row"
            except (ValueError, TypeError, KeyError, OverflowError) as exc:
                record, reason = None, str(exc)
            planned.append({"old_row_id": row["id"], "disposition": "eligible" if record else "quarantined",
                            "reason": reason, "record": record})
        if _digest(source_db) != source_hash or _digest(app_db) != app_hash:
            raise ValueError("paired backups changed during validation")
        if apply:
            if output_db.exists():
                try:
                    with _readonly(output_db) as existing:
                        marker = existing.execute("SELECT backup_id,app_backup_id,model_version,config_hash FROM mastery_event_migration_source").fetchone()
                        if marker is None or tuple(marker) != (source_hash, app_hash, MODEL_VERSION, projection_hash):
                            raise ValueError("source or projection config changed; use a new shadow output")
                except sqlite3.DatabaseError as exc:
                    raise ValueError("output is not this event migration shadow; use a new file") from exc
            else:
                output_db.parent.mkdir(parents=True, exist_ok=True)
                with output_db.open("xb"):
                    pass
                target = sqlite3.connect(output_db)
                try:
                    source.backup(target)
                finally:
                    target.close()
    result = {"backup_id": source_hash, "app_backup_id": app_hash, "model_version": MODEL_VERSION,
              "config_hash": projection_hash, "dry_run": not apply, "total": len(planned),
              "eligible": sum(row["record"] is not None for row in planned),
              "quarantined": sum(row["record"] is None for row in planned), "revisions_inserted": 0, "duplicates": 0,
              "rows": [{key: value for key, value in row.items() if key != "record"} for row in planned]}
    if not apply:
        return result
    db = Database(output_db, migrations=MASTERY_MIGRATIONS)
    try:
        with db.transaction():
            db.execute("""CREATE TABLE IF NOT EXISTS mastery_event_migration_source (
                backup_id TEXT PRIMARY KEY,app_backup_id TEXT NOT NULL,model_version TEXT NOT NULL,
                config_hash TEXT NOT NULL,actor_user_id INTEGER NOT NULL)""")
            db.execute("INSERT OR IGNORE INTO mastery_event_migration_source VALUES (?,?,?,?,?)",
                       (source_hash, app_hash, MODEL_VERSION, projection_hash, actor))
            db.execute("""CREATE TABLE IF NOT EXISTS mastery_event_migration_rows (
                backup_id TEXT NOT NULL,old_row_id INTEGER NOT NULL,disposition TEXT NOT NULL,reason TEXT NOT NULL,
                event_id TEXT,PRIMARY KEY(backup_id,old_row_id))""")
        by_owner: dict[int, list[dict]] = {}
        for row in planned:
            if row["record"] is not None:
                by_owner.setdefault(row["record"]["owner_user_id"], []).append(row["record"])
        # Each call owns a real commit; commit_version never describes a
        # savepoint inside a larger transaction that was not independently committed.
        for owner, records in sorted(by_owner.items()):
            outcome = ingest_event_records(MasteryStore(db, owner_user_id=owner), records,
                                           projection_config, actor_user_id=actor)
            result["revisions_inserted"] += outcome["revisions_inserted"]
            result["duplicates"] += outcome["duplicates"]
        with db.transaction():
            for row in planned:
                record = row["record"]
                db.execute("INSERT OR IGNORE INTO mastery_event_migration_rows VALUES (?,?,?,?,?)",
                           (source_hash, row["old_row_id"], "imported" if record else "quarantined", row["reason"],
                            record["event_id"] if record else None))
        if db.query_one("PRAGMA integrity_check")[0] != "ok":
            raise ValueError("shadow integrity_check failed")
    finally:
        db.close()
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-db", required=True, type=Path)
    parser.add_argument("--app-db", required=True, type=Path)
    parser.add_argument("--actor-user-id", required=True, type=int)
    parser.add_argument("--output-db", type=Path)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        result = migrate_events(args.source_db, args.app_db, actor_user_id=args.actor_user_id,
                                output_db=args.output_db, apply=args.apply)
    except (ValueError, OSError, sqlite3.DatabaseError) as exc:
        parser.exit(2, f"event migration refused: {exc}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
