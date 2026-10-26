from __future__ import annotations

import hashlib
import json
import sqlite3

import pytest

from backend.infrastructure.db import Database
from mastery_engine import MasteryStore, _mastery_schema_migration, ingest_records
from tools.migrate_mastery_scope import migrate_scope


@pytest.fixture
def history(tmp_path):
    app_path = tmp_path / "app-backup.db"
    app = Database(app_path)
    app.execute("INSERT INTO users(id,username,password_hash,role,created_at,updated_at) VALUES (1,'reviewer','unused','admin','2026-01-01','2026-01-01')")
    for owner in (2, 3):
        app.execute("INSERT INTO users(id,username,password_hash,role,created_at,updated_at) VALUES (?,?,'unused','teacher','2026-01-01','2026-01-01')", (owner, f"teacher-{owner}"))
        app.execute("INSERT INTO students(id,student_id,name,created_by,created_at,updated_at) VALUES (?,'S001','Student',?,'2026-01-01','2026-01-01')", (owner * 10, owner))
    app.close()
    source = tmp_path / "mastery-backup.db"
    db = Database(source, migrations=[_mastery_schema_migration])
    evidence = json.dumps({"skill_tags": ["algebra", "geometry"], "confidence": 1,
                           "method_correctness": 1, "solution_completeness": 1, "error_type": "unknown"})
    for skill in ("algebra", "geometry"):
        db.execute("""INSERT INTO evidence_chain(student_id,event_time,source_type,source_id,problem_id,skill_id,
                   score_ratio,s_before,s_after,evidence_json) VALUES ('S001','2026-01-01T00:00:00+00:00','exam','same-exam','Q1',?,1,0.1,0.99,?)""", (skill, evidence))
        db.execute("INSERT INTO student_mastery VALUES ('S001',?,0.99,'2026-01-01',0.1)", (skill,))
    db.close()
    backup_id = hashlib.sha256(source.read_bytes()).hexdigest()
    proof = {"kind": "manual_review", "reviewed_by": 1, "reviewed_at": "2026-09-14T00:00:00+00:00",
             "basis": "Reviewed original student answer sheet and assignment ledger", "evidence_refs": ["archive:answer-sheet-sha256"]}
    mapping = {"backup_id": backup_id, "mappings": [
        {"evidence_id": n, "owner_user_id": 2, "student_pk": 20, "proof": proof} for n in (1, 2)]}
    mapping_path = tmp_path / "reviewed-mapping.json"
    mapping_path.write_text(json.dumps(mapping), encoding="utf-8")
    return source, app_path, mapping_path, mapping


def test_dry_run_is_read_only_and_does_not_infer_from_student_code(history, tmp_path):
    source, app_path, mapping_path, mapping = history
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    app_hash = hashlib.sha256(app_path.read_bytes()).hexdigest()
    mapping["mappings"] = []
    mapping_path.write_text(json.dumps(mapping), encoding="utf-8")
    output = tmp_path / "shadow.db"
    result = migrate_scope(source, app_path, mapping_path, output_db=output, apply=False)
    assert result["eligible"] == 0
    assert result["quarantined"] == 2
    assert not output.exists()
    assert hashlib.sha256(source.read_bytes()).hexdigest() == source_hash
    assert hashlib.sha256(app_path.read_bytes()).hexdigest() == app_hash


def test_replay_each_legacy_skill_once_and_rerun_without_duplicates(history, tmp_path):
    source, app_path, mapping_path, mapping = history
    output = tmp_path / "shadow.db"
    first = migrate_scope(source, app_path, mapping_path, output_db=output, apply=True)
    assert first["imported"] == 2
    second = migrate_scope(source, app_path, mapping_path, output_db=output, apply=True)
    assert second["imported"] == 0
    assert second["already_imported"] == 2
    store = MasteryStore(output, owner_user_id=2)
    try:
        assert len(store.list_recent_changes(20)) == 2
        assert [row["mastery"] for row in store.list_student_mastery(20)] == [0.625, 0.625]
        assert store.conn.execute("SELECT COUNT(*) FROM legacy_evidence_chain").fetchone()[0] == 2
        assert store.conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        store.close()


def test_ambiguous_and_unverified_mappings_are_quarantined(history, tmp_path):
    source, app_path, mapping_path, mapping = history
    mapping["mappings"].append(dict(mapping["mappings"][0], owner_user_id=3, student_pk=30))
    mapping["mappings"][1]["proof"] = {"kind": "student_code", "basis": "same student ID"}
    mapping_path.write_text(json.dumps(mapping), encoding="utf-8")
    output = tmp_path / "shadow.db"
    result = migrate_scope(source, app_path, mapping_path, output_db=output, apply=True)
    assert result["imported"] == 0
    assert result["quarantined"] == 2
    with sqlite3.connect(output) as db:
        assert db.execute("SELECT COUNT(*) FROM evidence_chain").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM mastery_migration_rows WHERE disposition='quarantined'").fetchone()[0] == 2


def test_rejects_wrong_backup_and_existing_unrelated_output(history, tmp_path):
    source, app_path, mapping_path, mapping = history
    mapping["backup_id"] = "wrong"
    mapping_path.write_text(json.dumps(mapping), encoding="utf-8")
    with pytest.raises(ValueError, match="backup"):
        migrate_scope(source, app_path, mapping_path)
    mapping["backup_id"] = hashlib.sha256(source.read_bytes()).hexdigest()
    mapping_path.write_text(json.dumps(mapping), encoding="utf-8")
    output = tmp_path / "unrelated.db"
    output.write_bytes(b"do not overwrite")
    with pytest.raises(ValueError):
        migrate_scope(source, app_path, mapping_path, output_db=output, apply=True)
    assert output.read_bytes() == b"do not overwrite"


def test_changed_mapping_requires_a_new_shadow(history, tmp_path):
    source, app_path, mapping_path, mapping = history
    output = tmp_path / "shadow.db"
    migrate_scope(source, app_path, mapping_path, output_db=output, apply=True)
    mapping["mappings"][0]["owner_user_id"] = 3
    mapping["mappings"][0]["student_pk"] = 30
    mapping_path.write_text(json.dumps(mapping), encoding="utf-8")
    with pytest.raises(ValueError, match="new shadow"):
        migrate_scope(source, app_path, mapping_path, output_db=output, apply=True)


def test_changed_paired_app_backup_requires_a_new_shadow(history, tmp_path):
    source, app_path, mapping_path, mapping = history
    output = tmp_path / "shadow.db"
    first = migrate_scope(source, app_path, mapping_path, output_db=output, apply=True)
    assert first["app_backup_id"] == hashlib.sha256(app_path.read_bytes()).hexdigest()
    # Even a changed roster field means this is a different paired backup.
    app = sqlite3.connect(app_path)
    try:
        app.execute("UPDATE students SET name='Reviewed correction' WHERE id=20")
        app.commit()
    finally:
        app.close()
    with pytest.raises(ValueError, match="new shadow"):
        migrate_scope(source, app_path, mapping_path, output_db=output, apply=True)


def test_backup_shadow_switch_and_restore_preserve_post_switch_evidence(history, tmp_path):
    source, app_path, mapping_path, mapping = history

    def backup(source_path, destination_path):
        original = sqlite3.connect(source_path.as_uri() + "?mode=ro", uri=True)
        destination = sqlite3.connect(destination_path)
        try:
            original.backup(destination)
        finally:
            destination.close()
            original.close()

    # All writers are closed by the fixture. Make a paired maintenance backup.
    source_backup = tmp_path / "maintenance-mastery.db"
    app_backup = tmp_path / "maintenance-app.db"
    backup(source, source_backup)
    backup(app_path, app_backup)
    mapping["backup_id"] = hashlib.sha256(source_backup.read_bytes()).hexdigest()
    mapping_path.write_text(json.dumps(mapping), encoding="utf-8")

    shadow = tmp_path / "active-shadow.db"
    assert migrate_scope(source_backup, app_backup, mapping_path, output_db=shadow, apply=True)["imported"] == 2
    before_switch = tmp_path / "before-switch.db"
    backup(shadow, before_switch)
    original_backup_hash = hashlib.sha256(before_switch.read_bytes()).hexdigest()

    # Selecting the shadow as the store path models the configuration cutover.
    store = MasteryStore(shadow, owner_user_id=2)
    try:
        ingest_records(store, [{"student_id": "S001", "student_pk": 20,
                               "timestamp": "2026-09-14T01:00:00+00:00", "problem_id": "NEW",
                               "source_type": "practice", "source_id": "post-switch", "score": 1,
                               "max_score": 1, "skill_tags": ["algebra"]}])
        assert len(store.list_recent_changes(20)) == 3
    finally:
        store.close()

    # Preserve the newer state before restoring into a third, fresh file.
    after_switch = tmp_path / "after-switch-preserved.db"
    backup(shadow, after_switch)
    restored = tmp_path / "restored-before-switch.db"
    backup(before_switch, restored)
    with sqlite3.connect(restored) as db:
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert db.execute("SELECT COUNT(*) FROM evidence_chain").fetchone()[0] == 2
        assert db.execute("SELECT COUNT(*) FROM legacy_evidence_chain").fetchone()[0] == 2
        assert db.execute("SELECT COUNT(*) FROM mastery_migration_rows WHERE disposition='imported'").fetchone()[0] == 2
    with sqlite3.connect(after_switch) as db:
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert db.execute("SELECT COUNT(*) FROM evidence_chain").fetchone()[0] == 3
        assert db.execute("SELECT owner_user_id,student_pk FROM evidence_chain WHERE source_id='post-switch'").fetchone() == (2, 20)
    assert hashlib.sha256(before_switch.read_bytes()).hexdigest() == original_backup_hash


def test_scope_migration_refuses_to_append_v1_after_event_ledger_is_in_use(history, tmp_path):
    from mastery_engine import ingest_event_records
    source, app_path, mapping_path, _ = history
    output = tmp_path / "shadow.db"
    migrate_scope(source, app_path, mapping_path, output_db=output, apply=True)
    store = MasteryStore(output, owner_user_id=2)
    try:
        ingest_event_records(store, [{"student_pk": 20, "student_id": "S001", "event_id": "new",
                                     "timestamp": "2026-01-02T00:00:00Z", "source_type": "exam", "source_id": "new",
                                     "problem_id": "Q1", "score": 1, "max_score": 1, "skill_tags": ["K"]}], actor_user_id=1)
    finally:
        store.close()
    with pytest.raises(ValueError, match="event ledger"):
        migrate_scope(source, app_path, mapping_path, output_db=output, apply=True)
