"""Independent synthetic checks of reference evidence migration and approval CAS."""
from concurrent.futures import ThreadPoolExecutor
import json
import sqlite3
from threading import Barrier

import pytest

from backend.application.audit_service import AuditService
from backend.application.paper_service import PaperService
from backend.application.project_state_service import ProjectStateService
from backend.domain.errors import ProjectConflict
from backend.infrastructure.db import Database
from backend.infrastructure.repositories import AuditRepository, PaperRepository
from backend.infrastructure.storage import LocalFileStorage


def _service(db, storage):
    repo = PaperRepository(db)
    audit = AuditService(AuditRepository(db))
    state = ProjectStateService(repo, audit)
    service = PaperService(paper_repo=repo, storage=LocalFileStorage(storage), audit=audit,
                           state_service=state, require_reference_manifest=True)
    return repo, state, service


def _seed_user(db, actor=1):
    db.execute("INSERT INTO users(id,username,password_hash,role,created_at,updated_at) VALUES (?,?,'unused','teacher','2026-01-01','2026-01-01')",
               (actor, f"synthetic-{actor}"))


@pytest.fixture
def old_database(tmp_path):
    path = tmp_path / "legacy-app.db"
    migrations = list(Database._DEFAULT_MIGRATIONS)
    before_references = next(i for i, migration in enumerate(migrations)
                             if migration.__name__ == "_migration_0004_reference_evidence")
    db = Database(path, migrations=migrations[:before_references])
    _seed_user(db)
    PaperRepository(db).create_project(project_id="legacy", title="Synthetic", subject="math", grade="8", created_by=1)
    raw = json.dumps({"sub_question_id": "2", "original_marker": "保留原始依据", "nested": {"score": None}}, ensure_ascii=False)
    db.execute("""INSERT INTO paper_reference_answers(
        id,project_id,question_id,answer_text,final_answer,steps,analysis,source,confidence,warnings,raw_json,created_at)
        VALUES (41,'legacy','Q1','Original answer','3','["step"]','Original analysis','generated_fallback',0.7,'["check"]',?,'2026-01-01')""", (raw,))
    original = dict(db.query_one("SELECT * FROM paper_reference_answers WHERE id=41"))
    db.close()
    return path, migrations[:before_references], original


def test_old_reference_upgrade_preserves_id_raw_source_and_reinitializes_idempotently(old_database):
    path, _, original = old_database
    for _ in range(2):
        db = Database(path)
        try:
            row = dict(db.query_one("SELECT * FROM paper_reference_answers WHERE id=41"))
            assert {key: row[key] for key in original} == original
            assert row["sub_question_id"] == "2"
            assert row["review_status"] == "unreviewed"
            assert row["reviewed_manifest_hash"] is None
            assert db.query_one("SELECT COUNT(*) FROM paper_reference_answers")[0] == 1
            assert db.query_one("SELECT version FROM schema_version")[0] == len(Database._DEFAULT_MIGRATIONS)
            assert db.query_one("SELECT name FROM sqlite_master WHERE name='approved_report_revisions'")
            assert db.query_one("PRAGMA integrity_check")[0] == "ok"
        finally:
            db.close()


def test_reference_table_rebuild_failure_rolls_back_and_next_start_recovers(old_database):
    path, earlier, original = old_database
    db = Database(path, migrations=earlier)
    try:
        def deny_drop(action, first, second, database, trigger):
            if action == sqlite3.SQLITE_DROP_TABLE and first == "paper_reference_answers":
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK
        db.conn.set_authorizer(deny_drop)
        with pytest.raises(sqlite3.DatabaseError, match="authorized"):
            Database._migration_0004_reference_evidence(db)
        db.conn.set_authorizer(None)
        assert dict(db.query_one("SELECT * FROM paper_reference_answers WHERE id=41")) == original
        assert not db.query_one("SELECT name FROM sqlite_master WHERE name='paper_reference_answers_v3'")
        assert db.query_one("SELECT version FROM schema_version")[0] == len(earlier)
    finally:
        db.conn.set_authorizer(None)
        db.close()
    upgraded = Database(path)
    try:
        assert upgraded.query_one("SELECT sub_question_id FROM paper_reference_answers WHERE id=41")[0] == "2"
        assert upgraded.query_one("PRAGMA integrity_check")[0] == "ok"
    finally:
        upgraded.close()


def test_reference_rebuild_keeps_parent_foreign_key_when_enforcement_is_enabled(old_database):
    path, earlier, _ = old_database
    db = Database(path, migrations=earlier)
    try:
        db.conn.execute("PRAGMA foreign_keys=ON")
        Database._migration_0004_reference_evidence(db)
        assert db.query_all("PRAGMA foreign_key_check") == []
        foreign_keys = db.query_all("PRAGMA foreign_key_list(paper_reference_answers)")
        assert [(row["table"], row["from"], row["to"]) for row in foreign_keys] == [
            ("paper_projects", "project_id", "project_id")]
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            with db.transaction():
                db.execute("INSERT INTO paper_reference_answers(project_id,question_id,created_at) VALUES ('absent','Q2','2026-01-01')")
        assert db.query_one("SELECT COUNT(*) FROM paper_reference_answers")[0] == 1
    finally:
        db.close()


@pytest.fixture
def approval_context(tmp_path):
    path = tmp_path / "approval.db"
    db = Database(path)
    _seed_user(db)
    _seed_user(db, 2)
    repo, state, service = _service(db, tmp_path / "storage")
    repo.create_project(project_id="p", title="Synthetic", subject="math", grade="8", created_by=1)
    for status in ("extracting", "review_questions", "review_answers"):
        state.transition("p", status, actor_user_id=1)
    repo.save_questions(project_id="p", questions=[{"question_id": "Q1", "content": "original", "max_score": 2}])
    repo.save_reference_answers(project_id="p", answers=[
        {"question_id": "Q1", "sub_question_id": "1", "final_answer": "2", "source": "uploaded"},
        {"question_id": "Q1", "sub_question_id": "2", "final_answer": "3", "source": "generated_fallback"},
    ])
    yield path, db, repo, service, tmp_path
    db.close()


def test_question_change_inside_transaction_invalidates_old_manifest_without_partial_approval(approval_context):
    _, db, repo, service, _ = approval_context
    expected = repo.reference_manifest_hash("p")
    audits = db.query_one("SELECT COUNT(*) FROM audit_logs")[0]
    with db.transaction():
        repo.save_questions(project_id="p", questions=[{"question_id": "Q1", "content": "corrected", "max_score": 3}])
        with pytest.raises(ProjectConflict):
            service.approve_reference_answers(project_id="p", actor_user_id=1, expected_manifest_hash=expected)
    assert repo.get_questions("p")[0]["content"] == "corrected"
    assert repo.get_project("p")["status"] == "review_answers"
    assert all(row["review_status"] == "unreviewed" for row in repo.get_reference_answers("p"))
    assert db.query_one("SELECT COUNT(*) FROM audit_logs")[0] == audits


def test_second_connection_question_edit_rejects_stale_approval_atomically(approval_context):
    path, db, repo, service, directory = approval_context
    expected = repo.reference_manifest_hash("p")
    audits = db.query_one("SELECT COUNT(*) FROM audit_logs")[0]
    other = Database(path)
    try:
        second, _, _ = _service(other, directory / "storage-other")
        with other.transaction():
            second.save_questions(project_id="p", questions=[{"question_id": "Q1", "content": "new from other connection", "max_score": 5}])
        with pytest.raises(ProjectConflict):
            service.approve_reference_answers(project_id="p", actor_user_id=1, expected_manifest_hash=expected)
        assert repo.get_project("p")["status"] == "review_answers"
        assert all(row["reviewed_by"] is None for row in repo.get_reference_answers("p"))
        assert db.query_one("SELECT COUNT(*) FROM audit_logs")[0] == audits
    finally:
        other.close()


def test_concurrent_reference_approvals_have_one_winner_and_no_partial_loser_writes(approval_context):
    path, db, repo, service, directory = approval_context
    expected = repo.reference_manifest_hash("p")
    audits = db.query_one("SELECT COUNT(*) FROM audit_logs")[0]
    other = Database(path)
    _, _, second_service = _service(other, directory / "storage-other")
    barrier = Barrier(2)
    def approve(candidate, actor):
        barrier.wait(timeout=5)
        try:
            candidate.approve_reference_answers(project_id="p", actor_user_id=actor, expected_manifest_hash=expected)
            return actor
        except ProjectConflict:
            return None
    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            left = executor.submit(approve, service, 1)
            right = executor.submit(approve, second_service, 2)
            results = [left.result(timeout=10), right.result(timeout=10)]
        assert results.count(None) == 1
        winner = next(actor for actor in results if actor is not None)
        assert repo.get_project("p")["status"] == "ready"
        rows = repo.get_reference_answers("p")
        assert len(rows) == 2
        assert all(row["review_status"] == "approved" and row["reviewed_by"] == winner for row in rows)
        assert db.query_one("SELECT COUNT(*) FROM audit_logs")[0] == audits + 1
    finally:
        other.close()
