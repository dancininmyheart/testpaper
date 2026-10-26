from types import SimpleNamespace

import pytest

from backend.application.analysis_service import AnalysisService, JobCreateInput
from backend.application.audit_service import AuditService
from backend.application.project_state_service import ProjectStateService
from backend.infrastructure.db import Database
from backend.infrastructure.repositories import AnalysisRepository, AuditRepository, PaperRepository
from backend.infrastructure.storage import LocalFileStorage


@pytest.fixture
def service(tmp_path):
    db = Database(tmp_path / "app.db")
    paper_repo = PaperRepository(db)
    audit = AuditService(AuditRepository(db))
    service = AnalysisService(repo=AnalysisRepository(db), paper_repo=paper_repo,
        storage=LocalFileStorage(tmp_path / "storage"), audit=audit,
        runner=SimpleNamespace(run=lambda _: SimpleNamespace(result={}, stage_logs=[])),
        state_service=ProjectStateService(paper_repo, audit))
    yield service
    db.close()


def request_model():
    return JobCreateInput("S1", "paper_same_page", None, None, [], [])


def test_same_name_upload_preserves_original_bytes(service):
    args = dict(job_id="p1", category="paper_files", original_name="paper.png", content_type="image/png", index=1)
    first = service.storage.save_job_file(**args, content=b"old")
    second = service.storage.save_job_file(**args, content=b"new")
    assert first.local_path != second.local_path
    assert service.storage.read_bytes(first.local_path) == b"old"
    assert service.storage.read_bytes(second.local_path) == b"new"


def test_worker_cannot_claim_while_files_are_being_saved(service, monkeypatch):
    original = service.storage.save_job_file
    def save(**kwargs):
        assert service.process_next_queued_job() is False
        return original(**kwargs)
    monkeypatch.setattr(service.storage, "save_job_file", save)
    job_id = service.create_job(request=request_model(), created_by=1,
        upload_groups={"combined_files": [("a.png", b"a", "image/png"), ("b.png", b"b", "image/png")]})
    assert service.repo.get_job(job_id)["status"] == "queued"
    assert len(service.repo.list_job_files(job_id)) == 2


def test_audit_failure_rolls_back_job_and_files(service, monkeypatch):
    def fail(**kwargs):
        raise RuntimeError("audit failed")
    monkeypatch.setattr(service.audit, "log", fail)
    with pytest.raises(RuntimeError, match="audit failed"):
        service.create_job(request=request_model(), created_by=1,
            upload_groups={"combined_files": [("a.png", b"a", "image/png")]})
    assert service.repo.list_jobs(limit=10) == []
    assert service.repo.db.query_all("SELECT * FROM analysis_job_files") == []
    assert list(service.storage.root.rglob("*.png")) == []


def test_prepared_job_is_not_published_until_outer_transaction_commits(service):
    prepared = service.prepare_job(request=request_model(), created_by=1,
        upload_groups={"combined_files": [("a.png", b"a", "image/png")]})
    assert service.repo.get_job(prepared.job_id) is None
    with pytest.raises(RuntimeError):
        with service.repo.db.transaction():
            service.publish_prepared_job(prepared)
            raise RuntimeError("project status update failed")
    assert service.repo.get_job(prepared.job_id) is None
    service.discard_prepared_job(prepared)
    assert list(service.storage.root.rglob("*.png")) == []
