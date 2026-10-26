"""Review legacy ownership and replay an immutable backup into a shadow DB.

The default is a read-only dry run. This tool never switches application paths
or infers ownership from school codes, source IDs, or the old audit actor.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.infrastructure.db import Database
from mastery_engine import MASTERY_MIGRATIONS, MasteryStore, ingest_records, normalize_record, parse_time, positive_id


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


@contextmanager
def _readonly(path: Path):
    path = path.resolve()
    if not path.is_file():
        raise ValueError(f"backup file does not exist: {path}")
    wal = Path(str(path) + "-wal")
    if wal.exists() and wal.stat().st_size:
        raise ValueError("use a completed SQLite backup without an active WAL")
    connection = sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        yield connection
    finally:
        connection.close()


def _legacy_table(source: sqlite3.Connection) -> str:
    tables = {row[0] for row in source.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "legacy_evidence_chain" in tables:
        if source.execute("SELECT COUNT(*) FROM evidence_chain").fetchone()[0]:
            raise ValueError("backup already contains active scoped evidence; reconcile into a new shadow separately")
        return "legacy_evidence_chain"
    columns = {row[1] for row in source.execute("PRAGMA table_info(evidence_chain)")}
    if not columns or "owner_user_id" in columns:
        raise ValueError("backup does not contain unscoped evidence")
    return "evidence_chain"


def _resolve_mapping(row: dict[str, Any], candidates: list[dict[str, Any]], app: sqlite3.Connection) -> tuple[dict[str, Any] | None, str]:
    if not candidates:
        return None, "missing_mapping"
    if len(candidates) != 1:
        return None, "ambiguous_mapping"
    mapping = candidates[0]
    try:
        owner = positive_id(mapping.get("owner_user_id"), "owner_user_id")
        student_pk = positive_id(mapping.get("student_pk"), "student_pk")
        proof = mapping.get("proof")
        if not isinstance(proof, dict) or proof.get("kind") != "manual_review":
            return None, "unverified_provenance"
        reviewer = positive_id(proof.get("reviewed_by"), "reviewed_by")
        reviewed_at = parse_time(proof.get("reviewed_at"))
        if reviewed_at < parse_time(row["event_time"]):
            return None, "review_predates_evidence"
        if not isinstance(proof.get("basis"), str) or not proof["basis"].strip():
            return None, "missing_review_basis"
        refs = proof.get("evidence_refs")
        if not isinstance(refs, list) or not refs or any(not isinstance(ref, str) or not ref.strip() for ref in refs):
            return None, "missing_provenance_references"
        if app.execute("SELECT id FROM users WHERE id=? AND role='admin'", (reviewer,)).fetchone() is None:
            return None, "reviewer_not_admin"
        student = app.execute("SELECT id FROM students WHERE id=? AND created_by=? AND student_id=?",
                              (student_pk, owner, row["student_id"])).fetchone()
        if student is None:
            return None, "identity_mismatch"
        evidence = json.loads(row["evidence_json"])
        if not isinstance(evidence, dict):
            return None, "invalid_evidence"
        if not isinstance(row["skill_id"], str) or not row["skill_id"].strip():
            return None, "invalid_skill_id"
        # Legacy rows already represent one skill. Do not expand the original
        # whole-question skill_tags again, or one event will be counted twice.
        evidence["skill_tags"] = [row["skill_id"]]
        score = float(row["score_ratio"])
        if not 0 <= score <= 1:
            return None, "invalid_score_ratio"
        record = {"owner_user_id": owner, "student_pk": student_pk, "student_id": row["student_id"],
                  "timestamp": row["event_time"], "source_type": row["source_type"], "source_id": row["source_id"],
                  "problem_id": row["problem_id"], "score": score, "max_score": 1, "evidence": evidence}
        normalize_record(record)
        return record, "reviewed_unique_mapping"
    except (ValueError, TypeError, KeyError, OverflowError):
        return None, "invalid_mapping_or_evidence"


def migrate_scope(source_db: Path, app_db: Path, mapping_path: Path, *, output_db: Path | None = None,
                  apply: bool = False) -> dict[str, Any]:
    source_db, app_db, mapping_path = (Path(path).resolve() for path in (source_db, app_db, mapping_path))
    if output_db is not None:
        output_db = Path(output_db).resolve()
        if output_db in {source_db, app_db, mapping_path}:
            raise ValueError("output must be a separate shadow database")
    if apply and output_db is None:
        raise ValueError("--apply requires an explicit shadow output")
    mapping = json.loads(mapping_path.read_text(encoding="utf-8"))
    backup_id = _digest(source_db)
    app_backup_id = _digest(app_db)
    if not isinstance(mapping, dict) or mapping.get("backup_id") != backup_id:
        raise ValueError("mapping backup_id must match the source backup SHA-256")
    entries = mapping.get("mappings")
    if not isinstance(entries, list):
        raise ValueError("mappings must be a list")
    by_evidence: dict[int, list[dict[str, Any]]] = {}
    for item in entries:
        if not isinstance(item, dict):
            raise ValueError("each mapping must be an object")
        by_evidence.setdefault(positive_id(item.get("evidence_id"), "evidence_id"), []).append(item)
    mapping_digest = hashlib.sha256(json.dumps(entries, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    planned = []
    with _readonly(source_db) as source, _readonly(app_db) as app:
        table = _legacy_table(source)
        for raw in source.execute(f"SELECT * FROM {table} ORDER BY event_time, id"):
            row = dict(raw)
            record, reason = _resolve_mapping(row, by_evidence.get(row["id"], []), app)
            planned.append({"evidence_id": row["id"], "disposition": "eligible" if record else "quarantined",
                            "reason": reason, "record": record, "proof": by_evidence.get(row["id"], [])})
        unknown_ids = set(by_evidence) - {row["evidence_id"] for row in planned}
        if unknown_ids:
            raise ValueError("mapping references evidence IDs absent from this backup")
        if _digest(source_db) != backup_id:
            raise ValueError("source backup changed during validation")
        if _digest(app_db) != app_backup_id:
            raise ValueError("paired app backup changed during validation")
        if apply:
            if output_db.exists():
                try:
                    with _readonly(output_db) as existing:
                        marker = existing.execute("SELECT backup_id, mapping_digest, app_backup_id FROM mastery_migration_source").fetchone()
                        if marker is None or tuple(marker) != (backup_id, mapping_digest, app_backup_id):
                            raise ValueError("mapping or paired backup changed; build a new shadow database")
                except sqlite3.DatabaseError as exc:
                    raise ValueError("output is not a migration shadow; choose a new shadow") from exc
            else:
                output_db.parent.mkdir(parents=True, exist_ok=True)
                with output_db.open("xb"):
                    pass
                destination = sqlite3.connect(output_db)
                try:
                    source.backup(destination)
                finally:
                    destination.close()
    result = {"backup_id": backup_id, "app_backup_id": app_backup_id, "dry_run": not apply, "total": len(planned),
              "eligible": sum(row["record"] is not None for row in planned),
              "quarantined": sum(row["record"] is None for row in planned), "imported": 0, "already_imported": 0,
              "rows": [{key: value for key, value in row.items() if key not in {"record", "proof"}} for row in planned]}
    if not apply:
        return result
    db = Database(output_db, migrations=MASTERY_MIGRATIONS)
    try:
        if db.query_one("SELECT COUNT(*) FROM mastery_event_revisions")[0]:
            raise ValueError("event ledger is in use; do not append scoped v1 history after event migration")
        with db.transaction():
            db.execute("""CREATE TABLE IF NOT EXISTS mastery_migration_source (
                backup_id TEXT PRIMARY KEY, mapping_digest TEXT NOT NULL, app_backup_id TEXT NOT NULL,
                migration_version INTEGER NOT NULL)""")
            db.execute("INSERT OR IGNORE INTO mastery_migration_source VALUES (?, ?, ?, 1)",
                       (backup_id, mapping_digest, app_backup_id))
            db.execute("""CREATE TABLE IF NOT EXISTS mastery_migration_rows (
                backup_id TEXT NOT NULL, old_evidence_id INTEGER NOT NULL, disposition TEXT NOT NULL,
                owner_user_id INTEGER, student_pk INTEGER, reason TEXT NOT NULL, proof_json TEXT NOT NULL,
                PRIMARY KEY(backup_id, old_evidence_id))""")
            # Real chronological order, with the original id as stable tie-break.
            planned.sort(key=lambda row: (parse_time(row["record"]["timestamp"]).timestamp(), row["evidence_id"])
                         if row["record"] else (float("inf"), row["evidence_id"]))
            for row in planned:
                previous = db.query_one("SELECT disposition FROM mastery_migration_rows WHERE backup_id=? AND old_evidence_id=?",
                                        (backup_id, row["evidence_id"]))
                if previous is not None:
                    result["already_imported"] += previous["disposition"] == "imported"
                    continue
                record = row["record"]
                if record is not None:
                    store = MasteryStore(db, owner_user_id=record["owner_user_id"])
                    ingest_records(store, [record])
                    result["imported"] += 1
                db.execute("INSERT INTO mastery_migration_rows VALUES (?, ?, ?, ?, ?, ?, ?)",
                           (backup_id, row["evidence_id"], "imported" if record else "quarantined",
                            record["owner_user_id"] if record else None, record["student_pk"] if record else None,
                            row["reason"], json.dumps(row["proof"], ensure_ascii=False)))
        if db.query_one("PRAGMA integrity_check")[0] != "ok":
            raise ValueError("shadow database integrity_check failed")
    finally:
        db.close()
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-db", type=Path, required=True)
    parser.add_argument("--app-db", type=Path, required=True)
    parser.add_argument("--mapping", type=Path, required=True)
    parser.add_argument("--output-db", type=Path)
    parser.add_argument("--apply", action="store_true", help="Write only the explicitly named shadow DB.")
    args = parser.parse_args()
    try:
        result = migrate_scope(args.source_db, args.app_db, args.mapping, output_db=args.output_db, apply=args.apply)
    except (ValueError, OSError, sqlite3.DatabaseError) as exc:
        parser.exit(2, f"migration refused: {exc}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
