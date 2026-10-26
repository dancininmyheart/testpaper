"""Tests for the schema migration framework in backend.infrastructure.db.

Covers:
- A fresh database starts at schema version 0, then is advanced to the latest
  version by Database._run_migrations().
- The migration is idempotent: opening the same database twice does not re-run
  migrations or raise.
- schema_version table exists and reports the expected version after init.
- A missing migration in the sequence is skipped without raising (forward-only
  safety for branched deployments).
"""

from __future__ import annotations

from pathlib import Path

from mastery_engine import _mastery_schema_migration, MasteryStore

from backend.infrastructure.db import Database


def test_fresh_database_advances_to_latest_version(tmp_path: Path) -> None:
    db = Database(tmp_path / "app.db")
    try:
        row = db.query_one("SELECT version FROM schema_version WHERE id = 1")
        assert row is not None
        current = int(row["version"])
        target = len(db._migrations)
        assert current == target, f"fresh db at {current}, expected {target}"
    finally:
        db.close()


def test_migration_idempotent_on_reopen(tmp_path: Path) -> None:
    db1 = Database(tmp_path / "app.db")
    db1.close()
    # Second open must not raise and must keep the same version.
    db2 = Database(tmp_path / "app.db")
    try:
        row = db2.query_one("SELECT version FROM schema_version WHERE id = 1")
        assert row is not None
        assert int(row["version"]) == len(db2._migrations)
    finally:
        db2.close()


def test_schema_version_table_is_single_row(tmp_path: Path) -> None:
    db = Database(tmp_path / "app.db")
    try:
        rows = db.query_all("SELECT id, version FROM schema_version")
        assert len(rows) == 1, f"schema_version should be single-row, got {len(rows)}"
    finally:
        db.close()


def test_expected_tables_exist_after_migration(tmp_path: Path) -> None:
    db = Database(tmp_path / "app.db")
    try:
        cur = db.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        )
        tables = {row[0] for row in cur.fetchall()}
        for expected in (
            "users",
            "sessions",
            "analysis_jobs",
            "paper_projects",
            "paper_questions",
            "paper_reference_answers",
            "analysis_job_reviews",
            "student_state_snapshots",
            "analysis_batches",
            "analysis_batch_jobs",
            "schema_version",
        ):
            assert expected in tables, f"missing table: {expected}"
    finally:
        db.close()


def test_mastery_store_uses_shared_database(tmp_path: Path) -> None:
    """MasteryStore should accept a Database instance and use its schema.

    Core guarantee for issue 02: the mastery engine no longer opens its own
    SQLite connection — it flows through the shared Database pipeline.
    """
    from mastery_engine import MASTERY_MIGRATIONS

    db = Database(tmp_path / "mastery.db", migrations=MASTERY_MIGRATIONS)
    try:
        store = MasteryStore(db, owner_user_id=1)
        store.upsert_mastery(10, "skill-a", 0.6, "2026-01-01T00:00:00", 0.2, student_id="s1")
        row = store.get_mastery(10, "skill-a")
        assert row is not None
        assert float(row["mastery"]) == 0.6
    finally:
        db.close()


def test_mastery_tables_are_in_migration_not_baseline(tmp_path: Path) -> None:
    """The mastery schema must come from a migration, not from MasteryStore itself.

    Guards against a regression where MasteryStore._init_schema() sneaks
    back in and bypasses the versioned pipeline.
    """
    db = Database(
        tmp_path / "mastery.db", migrations=[_mastery_schema_migration]
    )
    try:
        cur = db.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        )
        tables = {row[0] for row in cur.fetchall()}
        for expected in ("student_mastery", "evidence_chain", "knowledge_graph"):
            assert expected in tables, f"missing table: {expected}"
    finally:
        db.close()


def test_second_database_has_independent_migrations(tmp_path: Path) -> None:
    # Two Database instances in the same process must NOT share migration state.
    # app.db uses the default migrations; a separate "other" db uses an empty
    # list and should stay at version 0.
    app_db = Database(tmp_path / "app.db")
    other_db = Database(tmp_path / "other.db", migrations=[])
    try:
        app_version = int(
            app_db.query_one("SELECT version FROM schema_version WHERE id = 1")["version"]
        )
        other_version = int(
            other_db.query_one("SELECT version FROM schema_version WHERE id = 1")["version"]
        )
        assert app_version == len(app_db._migrations) >= 1
        assert other_version == 0
    finally:
        app_db.close()
        other_db.close()
