from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from backend.infrastructure.db import Database
from backend.infrastructure.repositories import AnalysisRepository


def test_transaction_rolls_back_repository_writes(tmp_path):
    db = Database(tmp_path / "app.db")
    repo = AnalysisRepository(db)
    try:
        with pytest.raises(RuntimeError):
            with db.transaction():
                repo.create_job(job_id="rolled-back", student_id="S1", input_mode="paper_same_page", payload={}, created_by=1)
                raise RuntimeError("failure after job insert")
        assert repo.get_job("rolled-back") is None
    finally:
        db.close()


def test_nested_transaction_rolls_back_only_its_savepoint(tmp_path):
    db = Database(tmp_path / "app.db")
    try:
        with db.transaction():
            db.execute("INSERT INTO audit_logs(action, detail_json, created_at) VALUES ('before', '{}', '')")
            with pytest.raises(ValueError):
                with db.transaction():
                    db.execute("INSERT INTO audit_logs(action, detail_json, created_at) VALUES ('inner', '{}', '')")
                    raise ValueError("inner failed")
            db.execute("INSERT INTO audit_logs(action, detail_json, created_at) VALUES ('after', '{}', '')")
        assert [row["action"] for row in db.query_all("SELECT action FROM audit_logs ORDER BY id")] == ["before", "after"]
    finally:
        db.close()


def test_other_connection_cannot_see_uncommitted_job(tmp_path):
    db = Database(tmp_path / "app.db")
    other = Database(tmp_path / "app.db")
    try:
        with db.transaction():
            AnalysisRepository(db).create_job(job_id="complete", student_id="S1", input_mode="paper_same_page", payload={}, created_by=1)
            assert AnalysisRepository(other).get_job("complete") is None
        assert AnalysisRepository(other).get_job("complete") is not None
    finally:
        other.close()
        db.close()


def test_two_connections_claim_once(tmp_path):
    db = Database(tmp_path / "app.db")
    other = Database(tmp_path / "app.db")
    first, second = AnalysisRepository(db), AnalysisRepository(other)
    first.create_job(job_id="one", student_id="S1", input_mode="paper_same_page", payload={}, created_by=1)
    gate = Barrier(2)
    def claim(repo):
        gate.wait()
        return repo.claim_next_queued_job()
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            rows = list(pool.map(claim, (first, second)))
        assert sum(row is not None for row in rows) == 1
        assert first.get_job("one")["attempt_count"] == 1
    finally:
        other.close()
        db.close()
