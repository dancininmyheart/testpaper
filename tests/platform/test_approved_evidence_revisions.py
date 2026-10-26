import json
import pytest

from backend.domain.errors import ProjectConflict
from test_student_snapshot_refresh import snapshots


def test_approval_freezes_evidence_and_reapproval_is_idempotent(snapshots):
    _, db, service, _ = snapshots
    original = service.review_repo.list_approved_student_reports(student_id="S001", created_by=2)
    db.execute("UPDATE analysis_results SET result_json='{}' WHERE job_id='job-1'")
    actual = service.review_repo.list_approved_student_reports(student_id="S001", created_by=2)
    assert actual == original
    first = service.review_repo.approve_job(job_id="job-2", project_id="project-2", student_id="S001", reviewed_by=2)
    second = service.review_repo.approve_job(job_id="job-2", project_id="project-2", student_id="S001", reviewed_by=2)
    assert first["revision"] == second["revision"] == 1


def test_manual_override_cas_atomic_revision_and_snapshot(snapshots, monkeypatch):
    _, db, service, states = snapshots
    from backend.domain.learning_evidence import canonical_payload_hash
    raw = json.loads(db.query_one("SELECT result_json FROM analysis_results WHERE job_id='job-1'")[0])
    digest = canonical_payload_hash(raw)
    kwargs = dict(job_id="job-1", project_id="project-1", student_id="S001", actor_user_id=2,
                  expected_result_hash=digest, score_overrides=[{"question_id": "Q1", "score": 8, "max_score": 10}])
    original_save = states.save_snapshot
    monkeypatch.setattr(states, "save_snapshot", lambda **kw: (_ for _ in ()).throw(RuntimeError("projection failed")))
    with pytest.raises(RuntimeError):
        service.approve_report_and_refresh(**kwargs)
    assert json.loads(db.query_one("SELECT result_json FROM analysis_results WHERE job_id='job-1'")[0]) == raw
    assert db.query_one("SELECT MAX(revision) FROM approved_report_revisions WHERE job_id='job-1'")[0] == 1
    monkeypatch.setattr(states, "save_snapshot", original_save)
    review, _ = service.approve_report_and_refresh(**kwargs)
    assert review["revision"] == 2
    row = service.review_repo.list_approved_student_reports(student_id="S001", created_by=2)[0]["result"]["answer_trace_display"][0]
    assert row["score"] == 8 and row["manual_review"]["review_status"] == "approved"
    assert row["automatic_candidate"]["score"] == 1
    with pytest.raises(ProjectConflict):
        service.approve_report_and_refresh(**kwargs)


def test_running_result_cannot_be_approved_or_overwritten(snapshots):
    _, db, service, _ = snapshots
    db.execute("UPDATE analysis_jobs SET status='running' WHERE job_id='job-3'")
    before = db.query_one("SELECT result_json FROM analysis_results WHERE job_id='job-3'")[0]
    with pytest.raises(ProjectConflict):
        service.approve_report_and_refresh(job_id="job-3", project_id="project-3", student_id="S001", actor_user_id=2)
    assert db.query_one("SELECT COUNT(*) FROM approved_report_revisions WHERE job_id='job-3'")[0] == 0
    assert db.query_one("SELECT result_json FROM analysis_results WHERE job_id='job-3'")[0] == before
