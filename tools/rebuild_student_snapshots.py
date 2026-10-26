"""Preview or rebuild snapshots for explicitly selected students of one owner.

Defaults to read-only. This does not open the Flask application, the Mastery
database, the storage directory, or any model provider.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sqlite3
import sys
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.application.audit_service import AuditService
from backend.application.student_state_service import SOURCE_VERSION, StudentStateService
from backend.infrastructure.db import Database
from backend.infrastructure.repositories import AnalysisReviewRepository, AuditRepository, StudentRepository, StudentStateRepository


class _ReadOnlyDatabase:
    def __init__(self, path: Path):
        self.conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
        self.conn.row_factory = sqlite3.Row

    def query_one(self, sql: str, params: tuple = ()):
        return self.conn.execute(sql, params).fetchone()

    def query_all(self, sql: str, params: tuple = ()):
        return self.conn.execute(sql, params).fetchall()

    def close(self):
        self.conn.close()


def _service(db: Any, keyword_path: Path | None, model_version: str = SOURCE_VERSION) -> StudentStateService:
    return StudentStateService(student_repo=StudentRepository(db), review_repo=AnalysisReviewRepository(db),
                               state_repo=StudentStateRepository(db), keyword_path=keyword_path, model_version=model_version)


def _preview(service: StudentStateService, owner: int, student_id: str) -> dict[str, Any]:
    reports = service.prepare_reports_for_state(student_id=student_id, actor_user_id=owner)
    state = service.build_state_from_reports(student_id=student_id, reports=reports)
    snapshot = service.state_repo.get_snapshot(student_id=student_id, created_by=owner)
    previous = snapshot.get("source_version") if snapshot else None
    return {"student_id": student_id, "previous_version": previous, "target_version": service.model_version,
            "exam_count": state["summary"]["exam_count"], "needs_refresh": previous != service.model_version or any(
                (snapshot or {}).get("evidence", {}).get(key) != state["evidence"].get(key)
                for key in ("source_hash", "config_hash")),
            "previous_summary": (snapshot or {}).get("summary"), "target_summary": state["summary"],
            "config_hash": state["evidence"].get("config_hash"), "source_hash": state["evidence"].get("source_hash"),
            "excluded_observations": state["evidence"].get("excluded_observations", []),
            "legacy_unfrozen_reports": sum(r.get("lineage_status") != "frozen" for r in reports)}


def rebuild_snapshots(app_db: Path, *, owner_user_id: int, student_ids: list[str],
                      apply: bool = False, keyword_path: Path | None = None, model_version: str = SOURCE_VERSION) -> dict[str, Any]:
    path = Path(app_db).resolve()
    if not path.is_file():
        raise ValueError("explicit existing app database is required")
    if isinstance(owner_user_id, bool) or not isinstance(owner_user_id, int) or owner_user_id <= 0:
        raise ValueError("owner_user_id must be a positive integer")
    if not student_ids or any(not isinstance(code, str) or not code.strip() for code in student_ids):
        raise ValueError("explicit non-empty student_ids are required")
    codes = list(dict.fromkeys(code.strip() for code in student_ids))
    read_db = _ReadOnlyDatabase(path)
    try:
        service = _service(read_db, keyword_path, model_version)
        items = [_preview(service, owner_user_id, code) for code in codes]
    finally:
        read_db.close()
    result = {"dry_run": not apply, "owner_user_id": owner_user_id, "updated": 0, "items": items}
    if not apply:
        return result
    if model_version == SOURCE_VERSION and any(item["previous_version"] == "student_state_v3" for item in items):
        raise ValueError("v2 is shadow-only after v3; preserve the last verified snapshot and replay v3")
    db = Database(path)
    try:
        service = _service(db, keyword_path, model_version)
        with db.transaction():
            # Revalidate every target before publishing any refreshed snapshot.
            result["items"] = [_preview(service, owner_user_id, code) for code in codes]
            for item in result["items"]:
                if item["needs_refresh"]:
                    service.refresh_student_state(student_id=item["student_id"], actor_user_id=owner_user_id)
                    result["updated"] += 1
            AuditService(AuditRepository(db)).log(
                actor_user_id=None, action="student_snapshots_rebuilt", target_type="student_state",
                target_id=None, detail={"owner_user_id": owner_user_id, "student_ids": codes,
                                        "source_version": model_version, "updated": result["updated"]},
            )
    finally:
        db.close()
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-db", required=True, type=Path)
    parser.add_argument("--owner-user-id", required=True, type=int)
    parser.add_argument("--student-id", required=True, action="append", help="Repeat for each explicitly selected student.")
    parser.add_argument("--keyword-path", type=Path, default=Path(__file__).resolve().parents[1] / "key_word.json")
    parser.add_argument("--model-version", choices=[SOURCE_VERSION, "student_state_v3"], default=SOURCE_VERSION)
    parser.add_argument("--apply", action="store_true", help="Persist old-version snapshots in the explicit app DB.")
    args = parser.parse_args()
    try:
        result = rebuild_snapshots(args.app_db, owner_user_id=args.owner_user_id, student_ids=args.student_id,
                                   apply=args.apply, keyword_path=args.keyword_path, model_version=args.model_version)
    except (ValueError, LookupError, OSError, sqlite3.DatabaseError) as exc:
        parser.exit(2, f"rebuild refused: {exc}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
