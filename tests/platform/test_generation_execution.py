from pathlib import Path

import pytest

from backend.application.audit_service import AuditService
from backend.application.project_state_service import ProjectStateService
from backend.infrastructure.db import Database
from backend.infrastructure.repositories import AuditRepository, PaperRepository
from backend.infrastructure.repositories.generation import GenerationRepository
from backend.infrastructure.storage import LocalFileStorage


class FakeExamGeneration:
    def __init__(self, storage):
        self.storage = storage
        self.fail = False
        self.inputs = []

    def snapshot_options(self):
        return {"models": {"generation": "fake"}}

    def run_generation(self, *, project_id, questions, output_dir, generation_options, host_url=""):
        self.inputs.append(questions)
        if self.fail:
            raise RuntimeError("generation failed")
        output = Path(output_dir) / "generated_exam.md"
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text("# New generated paper", encoding="utf-8")
        return str(output)


@pytest.fixture
def generation(tmp_path):
    from backend.application.paper_generation_service import PaperGenerationService
    db = Database(tmp_path / "app.db")
    paper = PaperRepository(db)
    audit = AuditService(AuditRepository(db))
    state = ProjectStateService(paper, audit)
    paper.create_project(project_id="p1", title="paper", subject="math", grade="8", created_by=1)
    for status in ("extracting", "review_questions", "ready"):
        state.transition("p1", status, actor_user_id=1)
    paper.save_questions(project_id="p1", questions=[{"question_id": "q1", "content": "Original question"}])
    exam = FakeExamGeneration(LocalFileStorage(tmp_path / "storage"))
    service = PaperGenerationService(repo=GenerationRepository(db), paper_repo=paper,
        state_service=state, exam_generation_service=exam, audit=audit)
    yield service, exam
    db.close()


def test_submission_snapshots_inputs_and_reuses_active_job(generation):
    service, exam = generation
    job = service.submit(project_id="p1", actor_user_id=1)
    assert service.submit(project_id="p1", actor_user_id=1)["job_id"] == job["job_id"]
    service.paper_repo.save_questions(project_id="p1", questions=[{"question_id": "q1", "content": "Changed later"}])
    assert service.process_next_queued_job()
    assert exam.inputs[0][0]["stem"] == "Original question"
    assert service.repo.get_job(job["job_id"])["status"] == "succeeded"
    assert service.paper_repo.get_project("p1")["status"] == "paper_ready"
    assert service.repo.db.query_all("SELECT * FROM analysis_results") == []
    assert service.repo.db.query_all("SELECT * FROM analysis_jobs") == []


def test_failed_generation_retry_clears_error_and_publishes_current_markdown(generation):
    service, exam = generation
    job = service.submit(project_id="p1", actor_user_id=1)
    exam.fail = True
    assert service.process_next_queued_job()
    assert service.paper_repo.get_project("p1")["status"] == "error"
    assert service.repo.get_job(job["job_id"])["status"] == "failed"
    exam.fail = False
    retried = service.submit(project_id="p1", actor_user_id=1)
    assert retried["job_id"] == job["job_id"]
    assert service.process_next_queued_job()
    extra = service.paper_repo.get_project_extra("p1")
    assert extra["generated_paper_error"] == ""
    assert "attempt_2" in extra["generated_paper_path"]
    assert extra["generated_paper_pdf_path"] == ""
    assert Path(extra["generated_paper_path"]).is_file()


def test_late_generation_attempt_cannot_publish(generation, monkeypatch):
    service, exam = generation
    job = service.submit(project_id="p1", actor_user_id=1)
    original = exam.run_generation
    def delayed(**kwargs):
        result = original(**kwargs)
        service.repo.mark_job_failed(job["job_id"], error_message="interrupted", expected_attempt_count=1)
        service.state_service.transition("p1", "error", actor_user_id=None)
        service.retry(job_id=job["job_id"], actor_user_id=1)
        assert service.repo.claim_next_queued_job()["attempt_count"] == 2
        return result
    monkeypatch.setattr(exam, "run_generation", delayed)
    assert service.process_next_queued_job()
    assert not service.paper_repo.get_project_extra("p1").get("generated_paper_path")
    assert service.repo.get_job(job["job_id"])["status"] == "running"


def test_generation_recovery_marks_interrupted_without_model_replay(generation):
    service, exam = generation
    job = service.submit(project_id="p1", actor_user_id=1)
    service.repo.claim_next_queued_job()
    assert service.recover_stale_running_jobs() == 1
    assert service.repo.get_job(job["job_id"])["status"] == "failed"
    assert "WORKER_INTERRUPTED" in service.repo.get_job(job["job_id"])["error_message"]
    assert service.paper_repo.get_project("p1")["status"] == "error"
    assert not service.process_next_queued_job()
    assert exam.inputs == []


def test_duplicate_submission_does_not_reload_configuration(generation, monkeypatch):
    service, exam = generation
    job = service.submit(project_id="p1", actor_user_id=1)
    def unavailable():
        raise OSError("configuration unavailable")
    monkeypatch.setattr(exam, "snapshot_options", unavailable)
    assert service.submit(project_id="p1", actor_user_id=1)["job_id"] == job["job_id"]


def test_generation_rejects_active_student_analysis(generation):
    from backend.domain.errors import ProjectConflict
    from backend.infrastructure.repositories import AnalysisRepository
    service, _ = generation
    AnalysisRepository(service.repo.db).create_job(job_id="student-job", student_id="S1",
        input_mode="pre_split_questions", payload={}, created_by=1, paper_project_id="p1")
    with pytest.raises(ProjectConflict):
        service.submit(project_id="p1", actor_user_id=1)
    assert service.repo.get_active_project_job("p1") is None


def test_generation_retry_cannot_recover_other_stage_error(generation):
    service, exam = generation
    service.submit(project_id="p1", actor_user_id=1)
    exam.fail = True
    service.process_next_queued_job()
    service.state_service.transition("p1", "recognizing", actor_user_id=1)
    service.state_service.transition("p1", "error", actor_user_id=1)
    with pytest.raises(ValueError, match="generation"):
        service.submit(project_id="p1", actor_user_id=1)


def test_retry_capability_is_read_only_and_does_not_load_configuration(generation, monkeypatch):
    service, exam = generation
    assert service.can_retry_project("missing") is False
    assert service.can_retry_project("p1") is False
    job = service.submit(project_id="p1", actor_user_id=1)
    assert service.can_retry_project("p1") is False
    exam.fail = True
    service.process_next_queued_job()
    before = service.repo.db.conn.total_changes
    def unavailable():
        raise OSError("configuration unavailable")
    monkeypatch.setattr(exam, "snapshot_options", unavailable)
    assert service.can_retry_project("p1") is True
    assert service.repo.db.conn.total_changes == before
    assert service.repo.get_job(job["job_id"])["status"] == "failed"
    assert service.paper_repo.get_project("p1")["status"] == "error"


@pytest.mark.parametrize("blocker", ["active_analysis", "missing_questions", "missing_snapshot", "other_error", "latest_succeeded"])
def test_retry_capability_rejects_invalid_current_operation(generation, blocker):
    from backend.infrastructure.repositories import AnalysisRepository
    service, exam = generation
    job = service.submit(project_id="p1", actor_user_id=1)
    exam.fail = True
    service.process_next_queued_job()
    if blocker == "active_analysis":
        AnalysisRepository(service.repo.db).create_job(job_id="student-job", student_id="S1",
            input_mode="pre_split_questions", payload={}, created_by=1, paper_project_id="p1")
    elif blocker == "missing_questions":
        service.repo.db.execute("DELETE FROM paper_questions WHERE project_id='p1'")
    elif blocker == "missing_snapshot":
        service.repo.db.execute("UPDATE paper_generation_jobs SET payload_json='{}' WHERE job_id=?", (job["job_id"],))
    elif blocker == "other_error":
        service.state_service.transition("p1", "recognizing", actor_user_id=1)
        service.state_service.transition("p1", "error", actor_user_id=1)
    else:
        service.repo.db.execute("UPDATE paper_generation_jobs SET status='succeeded' WHERE job_id=?", (job["job_id"],))
    assert service.can_retry_project("p1") is False
