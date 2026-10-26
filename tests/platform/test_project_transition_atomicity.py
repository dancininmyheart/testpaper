from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from backend.application.audit_service import AuditService
from backend.application.project_state_service import ProjectStateService
from backend.infrastructure.db import Database
from backend.infrastructure.repositories import AuditRepository, PaperRepository


def build(path):
    db = Database(path)
    repo = PaperRepository(db)
    service = ProjectStateService(repo, AuditService(AuditRepository(db)))
    return db, repo, service


def test_audit_failure_rolls_back_status(tmp_path, monkeypatch):
    db, repo, service = build(tmp_path / "app.db")
    try:
        repo.create_project(project_id="p", title="test", subject="math", grade="g1", created_by=1)
        def fail(**kwargs):
            raise RuntimeError("audit failed")
        monkeypatch.setattr(service._audit, "log", fail)
        with pytest.raises(RuntimeError, match="audit failed"):
            service.transition("p", "extracting", actor_user_id=1)
        assert repo.get_project("p")["status"] == "draft"
    finally:
        db.close()


def test_two_connections_cannot_both_transition_expected_state(tmp_path):
    a, repo, first = build(tmp_path / "app.db")
    b, _, second = build(tmp_path / "app.db")
    try:
        repo.create_project(project_id="p", title="test", subject="math", grade="g1", created_by=1)
        barrier = Barrier(2)
        def change(service):
            barrier.wait()
            try:
                service.transition("p", "extracting", actor_user_id=1, expected_status="draft")
                return "ok"
            except Exception as exc:
                return type(exc).__name__
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(change, [first, second]))
        assert sorted(outcomes) == ["ProjectConflict", "ok"]
        assert len(a.query_all("SELECT * FROM audit_logs WHERE action='project_transition'")) == 1
    finally:
        a.close()
        b.close()
