from __future__ import annotations

import hashlib
import pytest

from backend.application.student_state_service import SOURCE_VERSION, StudentStateService
from backend.infrastructure.db import Database
from backend.infrastructure.repositories import AnalysisRepository, AnalysisReviewRepository, PaperRepository, StudentRepository, StudentStateRepository


@pytest.fixture
def snapshots(tmp_path):
    path = tmp_path / "app.db"
    db = Database(path)
    students = StudentRepository(db)
    reviews = AnalysisReviewRepository(db)
    states = StudentStateRepository(db)
    jobs = AnalysisRepository(db)
    papers = PaperRepository(db)
    service = StudentStateService(student_repo=students, review_repo=reviews, state_repo=states)
    for owner in (2, 3):
        db.execute("INSERT INTO users(id,username,password_hash,role,created_at,updated_at) VALUES (?,?,'unused','teacher','2026-01-01','2026-01-01')", (owner, f"teacher-{owner}"))
        students.create_student(student_id="S001", name="Test", grade="8", created_by=owner)
        states.save_snapshot(student_id="S001", created_by=owner, summary={"exam_count": 999}, mastery=[], literacy=[],
                             evidence={}, source_report_ids=[], source_version="student_state_v1", updated_at="old")
    for index, approved in ((1, True), (2, True), (3, False)):
        project_id, job_id = f"project-{index}", f"job-{index}"
        papers.create_project(project_id=project_id, title=project_id, subject="math", grade="8", created_by=2)
        jobs.create_job(job_id=job_id, student_id="S001", input_mode="pre_split_questions", payload={}, created_by=2,
                        paper_project_id=project_id)
        result = {"answer_trace_display": [{"question_id": "Q1", "score": index, "max_score": 10,
                                           "skill_tags": [f"skill-{index}"]}]}
        jobs.save_job_result(job_id=job_id, result=result)
        jobs.mark_job_succeeded(job_id, stage_logs=[])
        if approved:
            reviews.approve_job(job_id=job_id, project_id=project_id, student_id="S001", reviewed_by=2)
    yield path, db, service, states
    db.close()


def test_read_refreshes_old_snapshot_without_a_new_exam(snapshots):
    path, db, service, states = snapshots
    before = [tuple(row) for row in db.query_all("SELECT * FROM analysis_results ORDER BY job_id")]
    state = service.get_student_state(student_id="S001", actor_user_id=2)
    assert state["source_version"] == SOURCE_VERSION
    assert state["summary"]["exam_count"] == 2
    assert {item["skill_id"] for item in state["mastery"]} == {"skill-1", "skill-2"}
    assert states.get_snapshot(student_id="S001", created_by=3)["source_version"] == "student_state_v1"
    again = service.get_student_state(student_id="S001", actor_user_id=2)
    assert again["updated_at"] == state["updated_at"]
    assert [tuple(row) for row in db.query_all("SELECT * FROM analysis_results ORDER BY job_id")] == before


def test_concurrent_old_snapshot_reads_publish_one_current_version(snapshots):
    from concurrent.futures import ThreadPoolExecutor
    path, db, service, states = snapshots
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: service.get_student_state(student_id="S001", actor_user_id=2), range(2)))
    assert all(state["source_version"] == SOURCE_VERSION for state in results)
    assert results[0]["updated_at"] == results[1]["updated_at"]


def test_rebuild_tool_dry_run_and_explicit_owner_scope(snapshots, tmp_path):
    from tools.rebuild_student_snapshots import rebuild_snapshots
    path, db, service, states = snapshots
    # A checkpointed snapshot makes file equality an additional dry-run check.
    db.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    report = rebuild_snapshots(path, owner_user_id=2, student_ids=["S001"])
    assert report["dry_run"] is True
    assert report["items"][0]["exam_count"] == 2
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before
    assert states.get_snapshot(student_id="S001", created_by=2)["source_version"] == "student_state_v1"
    report = rebuild_snapshots(path, owner_user_id=2, student_ids=["S001"], apply=True)
    assert report["updated"] == 1
    assert states.get_snapshot(student_id="S001", created_by=2)["source_version"] == SOURCE_VERSION
    assert states.get_snapshot(student_id="S001", created_by=3)["source_version"] == "student_state_v1"


def test_rebuild_tool_rejects_unknown_member_before_writing(snapshots):
    from tools.rebuild_student_snapshots import rebuild_snapshots
    path, db, service, states = snapshots
    with pytest.raises(LookupError):
        rebuild_snapshots(path, owner_user_id=2, student_ids=["S001", "unknown"], apply=True)
    assert states.get_snapshot(student_id="S001", created_by=2)["source_version"] == "student_state_v1"
