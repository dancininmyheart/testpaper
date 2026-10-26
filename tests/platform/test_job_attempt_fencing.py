from types import SimpleNamespace

import pytest

from test_job_publication import service, request_model


def create(service):
    return service.create_job(request=request_model(), created_by=1,
        upload_groups={"combined_files": [("a.png", b"a", "image/png")]})


def test_cancel_does_not_revoke_running_task(service):
    job_id = create(service)
    service.repo.claim_next_queued_job()
    assert service.repo.mark_job_canceled(job_id) is False
    assert service.get_job(job_id)["status"] == "running"


def test_late_attempt_cannot_publish_result(service):
    job_id = create(service)
    def run(_):
        service.repo.mark_job_failed(job_id, error_message="interrupted")
        service.repo.retry_job(job_id)
        latest = service.repo.claim_next_queued_job()
        assert latest["attempt_count"] == 2
        return SimpleNamespace(result={"old_attempt": True}, stage_logs=[])
    service.runner = SimpleNamespace(run=run)
    assert service.process_next_queued_job()
    assert service.repo.get_job_result(job_id) is None
    assert service.get_job(job_id)["status"] == "running"
    assert service.get_job(job_id)["attempt_count"] == 2
    assert service.repo.db.query_all("SELECT id FROM audit_logs WHERE action='analysis_job_succeeded' AND target_id=?", (job_id,)) == []


def test_deleted_project_failure_is_persisted_without_escaping(service):
    service.repo.create_job(job_id="orphan", student_id="S1", input_mode="paper_answer_auto_key",
        payload={"_paper_project_id": "deleted"}, created_by=1, paper_project_id="deleted")
    assert service.process_next_queued_job()
    assert service.get_job("orphan")["status"] == "failed"
    job_id = create(service)
    assert service.process_next_queued_job()
    assert service.get_job(job_id)["status"] == "succeeded"


def test_recovery_marks_interrupted_without_replaying_model(service):
    job_id = create(service)
    service.repo.claim_next_queued_job()
    calls = []
    service.runner = SimpleNamespace(run=lambda p: calls.append(p))
    assert service.recover_stale_running_jobs() == 1
    assert service.get_job(job_id)["status"] == "failed"
    assert "WORKER_INTERRUPTED" in service.get_job(job_id)["error_message"]
    assert service.process_next_queued_job() is False
    assert calls == []


def test_retry_cannot_bypass_project_command(service):
    service.repo.create_job(job_id="project-job", student_id="S1", input_mode="pre_split_questions",
        payload={"_paper_project_id": "project"}, created_by=1)
    service.repo.mark_job_failed("project-job", error_message="failure")
    with pytest.raises(ValueError, match="project"):
        service.retry_job(job_id="project-job", actor_user_id=1)
    assert service.get_job("project-job")["status"] == "failed"


def test_reference_answer_failure_preserves_retry_stage_as_error(service):
    service.paper_repo.create_project(project_id="p1", title="paper", subject="", grade="", created_by=1)
    for status in ("extracting", "review_questions", "ready", "generating_answers"):
        service.state_service.transition("p1", status, actor_user_id=1)
    service.repo.create_job(job_id="references", student_id="paper", input_mode="pre_split_questions", created_by=1,
        paper_project_id="p1", payload={"_paper_questions": [{"question_id": "q1"}], "_stage_type": "generate_answers"})
    def fail(_):
        raise RuntimeError("reference generation failed")
    service.runner = SimpleNamespace(run=fail)
    assert service.process_next_queued_job()
    assert service.get_job("references")["status"] == "failed"
    assert service.paper_repo.get_project("p1")["status"] == "error"


def test_success_audit_is_written_for_current_attempt(service):
    job_id = create(service)
    service.process_next_queued_job()
    logs = service.repo.db.query_all("SELECT detail_json FROM audit_logs WHERE action='analysis_job_succeeded' AND target_id=?", (job_id,))
    assert len(logs) == 1


def test_failure_audit_error_does_not_rollback_failed_status(service, monkeypatch):
    job_id = create(service)
    def fail(_):
        raise RuntimeError("model failed")
    def audit_failure(**kwargs):
        raise RuntimeError("audit failed")
    service.runner = SimpleNamespace(run=fail)
    monkeypatch.setattr(service.audit, "log", audit_failure)
    assert service.process_next_queued_job()
    assert service.get_job(job_id)["status"] == "failed"
