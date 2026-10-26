from __future__ import annotations

import hashlib
import json
import sqlite3

import pytest

from backend.infrastructure.db import Database
from mastery_api import MasteryApiService
from mastery_engine import MasteryStore, ingest_event_records, ingest_records


@pytest.fixture
def history(tmp_path):
    app_path = tmp_path / "app-backup.db"
    app = Database(app_path)
    for identifier, role in ((1, "admin"), (2, "teacher")):
        app.execute("INSERT INTO users(id,username,password_hash,role,created_at,updated_at) VALUES (?,?,'unused',?,'2026-01-01','2026-01-01')",
                    (identifier, f"user-{identifier}", role))
    app.execute("INSERT INTO students(id,student_id,name,created_by,created_at,updated_at) VALUES (20,'S001','Synthetic',2,'2026-01-01','2026-01-01')")
    app.close()
    source = tmp_path / "scoped-backup.db"
    store = MasteryStore(source, owner_user_id=2)
    base = {"student_id": "S001", "student_pk": 20, "timestamp": "2026-01-01T00:00:00Z", "problem_id": "Q1",
            "source_type": "exam", "source_id": "same-exam", "score": 1, "max_score": 1,
            "evidence": {"skill_tags": ["K", "J"], "confidence": 1, "method_correctness": 1}}
    ingest_records(store, [base, dict(base, evidence={**base["evidence"], "skill_tags": ["K"]})])
    store._db.execute("CREATE TABLE mastery_migration_rows (backup_id TEXT, old_evidence_id INTEGER, disposition TEXT, PRIMARY KEY(backup_id,old_evidence_id))")
    store._db.execute("INSERT INTO mastery_migration_rows VALUES ('earlier-backup',17,'imported')")
    store.close()
    return source, app_path, base


def test_event_migration_dry_run_and_repeat_preserve_every_old_skill_row(history, tmp_path):
    from tools.migrate_mastery_events import migrate_events
    source, app_path, _ = history
    before = hashlib.sha256(source.read_bytes()).hexdigest()
    output = tmp_path / "shadow.db"
    preview = migrate_events(source, app_path, actor_user_id=1, output_db=output)
    assert preview["eligible"] == 3
    assert not output.exists()
    assert hashlib.sha256(source.read_bytes()).hexdigest() == before
    first = migrate_events(source, app_path, actor_user_id=1, output_db=output, apply=True)
    second = migrate_events(source, app_path, actor_user_id=1, output_db=output, apply=True)
    assert first["revisions_inserted"] == 3
    assert second["revisions_inserted"] == 0
    assert second["duplicates"] == 3
    store = MasteryStore(output, owner_user_id=2)
    try:
        assert store.conn.execute("SELECT COUNT(*) FROM evidence_chain").fetchone()[0] == 3
        assert tuple(store.conn.execute("SELECT * FROM mastery_migration_rows").fetchone()) == ("earlier-backup", 17, "imported")
        assert store.conn.execute("SELECT COUNT(*) FROM mastery_event_revisions").fetchone()[0] == 3
        assert [row[0] for row in store.conn.execute("SELECT origin_row_id FROM mastery_event_revisions ORDER BY origin_row_id")] == [1, 2, 3]
        api = MasteryApiService(store._db, owner_user_id=2, event_ledger_enabled=True)
        exam = api.get_exam_analysis("same-exam", as_of="2026-01-02T00:00:00Z")
        assert exam["attempt_count"] == 0
        assert exam["legacy_skill_row_count"] == 3
        assert store.conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        store.close()


def test_invalid_identity_and_time_are_quarantined_without_guessing(history, tmp_path):
    from tools.migrate_mastery_events import migrate_events
    source, app_path, _ = history
    connection = sqlite3.connect(source)
    try:
        connection.execute("UPDATE evidence_chain SET student_pk=999 WHERE id=1")
        connection.execute("UPDATE evidence_chain SET event_time='unknown' WHERE id=2")
        connection.commit()
    finally:
        connection.close()
    output = tmp_path / "shadow.db"
    result = migrate_events(source, app_path, actor_user_id=1, output_db=output, apply=True)
    assert result["quarantined"] == 2
    assert result["revisions_inserted"] == 1
    assert sorted(row["old_row_id"] for row in result["rows"] if row["disposition"] == "quarantined") == [1, 2]


def test_shadow_correction_keeps_legacy_origin_and_restore_preserves_new_events(history, tmp_path):
    from tools.migrate_mastery_events import migrate_events
    source, app_path, base = history
    output = tmp_path / "shadow.db"
    migrate_events(source, app_path, actor_user_id=1, output_db=output, apply=True)
    before, after, restored = (tmp_path / name for name in ("before.db", "after.db", "restored.db"))
    def backup(old, new):
        src, dst = sqlite3.connect(old), sqlite3.connect(new)
        try:
            src.backup(dst)
        finally:
            src.close()
            dst.close()
    backup(output, before)
    store = MasteryStore(output, owner_user_id=2)
    try:
        prior = store.conn.execute("SELECT event_id,normalized_payload FROM mastery_event_revisions ORDER BY seq LIMIT 1").fetchone()
        old_payload = json.loads(prior["normalized_payload"])["record"]
        correction = dict(old_payload, event_id=prior["event_id"], revision=2, expected_revision=1, score=0)
        ingest_event_records(store, [correction, dict(base, event_id="new-real-attempt", revision=1, expected_revision=0)], actor_user_id=1)
        current = store.conn.execute("SELECT origin_backup_id,origin_row_id FROM mastery_event_revisions WHERE event_id=? AND revision=2", (prior["event_id"],)).fetchone()
        assert current[0] == hashlib.sha256(source.read_bytes()).hexdigest()
        assert current[1] == 1
    finally:
        store.close()
    backup(output, after)
    backup(before, restored)
    for path, count in ((before, 3), (restored, 3), (after, 5)):
        db = sqlite3.connect(path)
        try:
            assert db.execute("SELECT COUNT(*) FROM mastery_event_revisions").fetchone()[0] == count
            assert db.execute("SELECT COUNT(*) FROM evidence_chain").fetchone()[0] == 3
            assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        finally:
            db.close()


def test_refuses_unrelated_output_or_non_admin_operator(history, tmp_path):
    from tools.migrate_mastery_events import migrate_events
    source, app_path, _ = history
    output = tmp_path / "keep.txt"
    output.write_bytes(b"do not replace")
    with pytest.raises(ValueError):
        migrate_events(source, app_path, actor_user_id=1, output_db=output, apply=True)
    assert output.read_bytes() == b"do not replace"
    with pytest.raises(ValueError, match="admin"):
        migrate_events(source, app_path, actor_user_id=2)


def test_migration_marker_binds_the_complete_projection_config(history, tmp_path):
    from backend.domain.mastery_events import config_hash
    from mastery_engine import EngineConfig, engine_config_payload
    from tools.migrate_mastery_events import migrate_events
    source, app_path, _ = history
    output = tmp_path / "shadow.db"
    result = migrate_events(source, app_path, actor_user_id=1, output_db=output, apply=True)
    expected = config_hash(engine_config_payload(EngineConfig()))
    assert result["config_hash"] == expected
    connection = sqlite3.connect(output)
    try:
        assert connection.execute("SELECT config_hash FROM mastery_event_migration_source").fetchone()[0] == expected
        connection.execute("UPDATE mastery_event_migration_source SET config_hash='different-config'")
        connection.commit()
    finally:
        connection.close()
    before = output.read_bytes()
    with pytest.raises(ValueError, match="source or projection config changed"):
        migrate_events(source, app_path, actor_user_id=1, output_db=output, apply=True)
    assert output.read_bytes() == before
