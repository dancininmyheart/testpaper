import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from backend.infrastructure.db import Database


def test_generation_jobs_migrate_old_database(tmp_path):
    db = Database(tmp_path / "app.db", migrations=Database._DEFAULT_MIGRATIONS[:1])
    db.close()
    db = Database(tmp_path / "app.db")
    try:
        assert db.query_all("SELECT * FROM paper_generation_jobs") == []
        assert db.query_one("SELECT version FROM schema_version WHERE id=1")["version"] == len(db._migrations)
    finally:
        db.close()


def test_generation_has_one_active_job_per_project(tmp_path):
    from backend.infrastructure.repositories.generation import GenerationRepository
    db = Database(tmp_path / "app.db")
    repo = GenerationRepository(db)
    try:
        repo.create_job(job_id="one", project_id="p1", created_by=1, payload={"questions": []})
        with pytest.raises(sqlite3.IntegrityError):
            repo.create_job(job_id="two", project_id="p1", created_by=1, payload={})
        assert repo.get_active_project_job("p1")["job_id"] == "one"
        assert db.query_all("SELECT * FROM analysis_jobs") == []
        assert db.query_all("SELECT * FROM analysis_results") == []
    finally:
        db.close()


def test_generation_claim_and_finish_use_current_attempt(tmp_path):
    from backend.infrastructure.repositories.generation import GenerationRepository
    db = Database(tmp_path / "app.db")
    other = Database(tmp_path / "app.db")
    first, second = GenerationRepository(db), GenerationRepository(other)
    first.create_job(job_id="one", project_id="p1", created_by=1, payload={})
    gate = Barrier(2)
    def claim(repo):
        gate.wait()
        return repo.claim_next_queued_job()
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            claimed = list(pool.map(claim, (first, second)))
        assert sum(row is not None for row in claimed) == 1
        assert first.mark_job_canceled("one") is False
        assert first.mark_job_failed("one", error_message="error", expected_attempt_count=1)
        assert first.retry_job("one")
        assert first.claim_next_queued_job()["attempt_count"] == 2
        assert not first.mark_job_succeeded("one", expected_attempt_count=1)
        assert first.get_job("one")["status"] == "running"
    finally:
        other.close()
        db.close()
