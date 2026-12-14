import hashlib
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from types import SimpleNamespace
from uuid import uuid4

import pytest

from backend.application.audit_service import AuditService
from backend.domain.errors import ProjectConflict
from backend.infrastructure.db import Database
from backend.infrastructure.repositories import AuditRepository, PaperRepository
from backend.infrastructure.storage import LocalFileStorage


def test_upgrade_existing_database_and_reopen(tmp_path):
    path = tmp_path / "old.db"
    db = Database(path, migrations=Database._DEFAULT_MIGRATIONS[:-1])
    db.close()
    for _ in range(2):
        db = Database(path)
        try:
            assert db.query_all("SELECT * FROM question_variant_jobs") == []
        finally:
            db.close()


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "app.db")
    try:
        PaperRepository(database).create_project(project_id="p", title="Math", subject="math",
                                                 grade="8", created_by=1)
        yield database
    finally:
        database.close()


def test_concurrent_claim_recovery_and_delete(db):
    from backend.infrastructure.repositories.variants import VariantRepository

    repo = VariantRepository(db)
    other = Database(db.path)
    gate = Barrier(2)

    def claim(repository):
        gate.wait()
        return repository.claim_next_queued_job()

    try:
        repo.create_job(job_id="one", project_id="p", question_id="Q1", created_by=1,
                        parent_job_id=None, request_id="one", input_hash="abc", payload={}, config={})
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = list(pool.map(claim, (repo, VariantRepository(other))))
        assert sum(job is not None for job in jobs) == 1
        paper = PaperRepository(other)
        assert paper.count_active_jobs_for_project("p") == 0
        with pytest.raises(ProjectConflict):
            paper.delete_project("p")
        assert repo.recover_stale_running_jobs() == 1
        assert repo.claim_next_queued_job()["execution_no"] == 2
        assert not repo.finish("one", 1, outcome="passed", stage="complete", attempts=1, issues=[])
        assert repo.get_job("one")["status"] == "running"
        assert repo.recover_stale_running_jobs() == 1
        assert paper.delete_project("p")
        assert repo.get_job("one")["status"] == "canceled"
        assert repo.claim_next_queued_job() is None
        assert repo.list_jobs(actor_user_id=1, is_admin=True) == []
    finally:
        other.close()


class FakeEngine:
    def snapshot(self):
        return {"version": "mock"}

    def run(self, *, source, image, output, config, progress):
        assert config == {"version": "mock"}
        assert (source is None) != (image is None)
        progress("verify", 2)
        (output / "result.md").write_text("verified", encoding="utf-8")
        return {"stage": "complete", "status": "passed", "attempts": 2, "issues": [],
                "question": {"stem": "new"}, "reference_solution": {"answers": ["2"]},
                "candidate_attempt": 2, "verification": {"status": "passed"}}


@pytest.fixture
def service(db, tmp_path):
    from backend.application.question_variant_service import QuestionVariantService
    from backend.infrastructure.repositories.variants import VariantRepository

    return QuestionVariantService(repo=VariantRepository(db), storage=LocalFileStorage(tmp_path / "data"),
                                  audit=AuditService(AuditRepository(db)), engine=FakeEngine())


def _image(service, data=b"test"):
    file = service.storage.save_job_file(job_id=uuid4().hex, category="q2q", original_name="test.png",
                                         content=data, content_type="image/png", index=0)
    path = service.storage._resolve_under_root(file.local_path)
    return {"image_path": path.relative_to(service.storage.root).as_posix(),
            "image_sha256": hashlib.sha256(data).hexdigest()}


def test_same_request_deduplicates_before_validate_and_does_not_replace_image(service, db):
    previous = service.submit(actor_user_id=1, request_id="r", payload=_image(service))
    replay = service.submit(actor_user_id=1, request_id="r", payload=_image(service),
                            validate=lambda: pytest.fail("unexpected validation on replay"))
    assert replay == previous
    with pytest.raises(ProjectConflict):
        service.submit(actor_user_id=1, request_id="r", payload=_image(service, b"edited"))
    assert db.query_one("SELECT COUNT(*) FROM audit_logs")[0] == 1
    assert service.read_image(previous) == b"test"
    assert service.process_next_queued_job()
    job = service.repo.get_job(previous["job_id"])
    assert (job["status"], job["outcome"], job["attempts"]) == ("succeeded", "passed", 2)
    assert service.read_result(job)["candidate_attempt"] == 2
    assert service.read_markdown(job) == b"verified"


def test_project_submit_rolls_back_on_audit_failure_and_respects_project_visibility(service, db, monkeypatch):
    kwargs = dict(actor_user_id=2, request_id="same", project_id="p", question_id="Q2",
                  payload={"source": {"question": {"stem": "1+1"}}})
    with monkeypatch.context() as patch:
        def fail(**_):
            raise RuntimeError()
        patch.setattr(service.audit, "log", fail)
        with pytest.raises(RuntimeError):
            service.submit(**kwargs)
        assert not service.process_next_queued_job()
    job = service.submit(**kwargs)
    image = service.submit(actor_user_id=1, request_id="same", payload=_image(service))
    rows = service.repo.list_jobs(actor_user_id=1, is_admin=False, project_id="p", question_id="Q2")
    assert [row["job_id"] for row in rows] == [job["job_id"]]
    assert "payload" not in rows[0] and "config" not in rows[0]
    assert not service.repo.list_jobs(actor_user_id=2, is_admin=False)
    assert len(service.repo.list_jobs(actor_user_id=2, is_admin=True)) == 2
    assert service.process_next_queued_job()
    assert PaperRepository(db).get_project("p")["status"] == "draft"
    assert PaperRepository(db).delete_project("p")
    assert service.repo.list_jobs(actor_user_id=2, is_admin=True)[0]["job_id"] == image["job_id"]
    assert db.query_all("SELECT * FROM analysis_jobs") == []
    assert db.query_all("SELECT * FROM paper_generation_jobs") == []


@pytest.mark.parametrize("outcome,status", [
    ("needs_review", "succeeded"), ("verification_failed", "succeeded"), ("error", "failed"),
    ("passed", "failed"),  # incomplete verification cannot pass
])
def test_only_complete_passed_results_publish(service, outcome, status):
    job = service.submit(actor_user_id=1, request_id="r", payload=_image(service))
    service.engine.run = lambda **_: dict(status=outcome, stage="verify", attempts=1, issues=["check"])
    service.process_next_queued_job()
    job = service.repo.get_job(job["job_id"])
    assert job["status"] == status
    assert job["outcome"] == (outcome if outcome != "passed" else "error")
    with pytest.raises(FileNotFoundError):
        service.read_markdown(job)


def test_tampered_image_stops_before_engine(service):
    payload = _image(service)
    job = service.submit(actor_user_id=1, request_id="r", payload=payload)
    with pytest.raises(FileNotFoundError):
        service.read_image({"payload": {**payload, "image_path": "../other.png"}})
    (service.storage.root / payload["image_path"]).write_bytes(b"changed")
    service.engine.run = lambda **_: pytest.fail("unexpected model call")
    assert service.process_next_queued_job()
    failed = service.repo.get_job(job["job_id"])
    assert failed["status"] == "failed"
    assert payload["image_path"] not in str(failed["issues"])


def test_invalid_snapshot_rejects_new_job_without_revealing_errors_or_breaking_replay(service):
    from backend.application.question_variant_service import VariantConfigError

    def broken():
        raise RuntimeError("sensitive details")

    payload = _image(service)
    original = service.submit(actor_user_id=1, request_id="existing", payload=payload)
    service.engine.snapshot = broken
    assert service.submit(actor_user_id=1, request_id="existing", payload=payload) == original
    with pytest.raises(VariantConfigError) as exc:
        service.submit(actor_user_id=1, request_id="new", payload=payload)
    assert "sensitive" not in str(exc.value)
    assert service.repo.get_request(1, "new") is None


def test_missing_artifacts_never_fall_back_to_previous_execution(service):
    job = service.submit(actor_user_id=1, request_id="read", payload=_image(service))
    service.repo.claim_next_queued_job()
    old = service.storage.root / "question_variants" / job["job_id"] / "run_1"
    old.mkdir(parents=True)
    (old / "result.md").write_bytes(b"old")
    (old / "result.json").write_bytes(b'{"status":"passed"}')
    service.recover_stale_running_jobs()
    service.process_next_queued_job()
    final = service.repo.get_job(job["job_id"])
    current = old.parent / "run_2"
    (current / "result.md").unlink()
    (current / "result.json").write_bytes(b"broken")
    assert service.read_result(final) is None
    with pytest.raises(FileNotFoundError):
        service.read_markdown(final)


def test_worker_recovers_interrupted_job_and_rotates_all_queues(service):
    from backend.application.job_worker import JobWorker

    job = service.submit(actor_user_id=1, request_id="r", payload=_image(service))
    service.repo.claim_next_queued_job()
    order = []
    done = Event()

    def process(queue):
        if len(order) >= 4:
            done.set()
            return False
        order.append(queue)
        return True

    def busy(queue):
        return SimpleNamespace(repo=service.repo, recover_stale_running_jobs=lambda: 0,
                               process_next_queued_job=lambda: process(queue))

    class Engine(FakeEngine):
        def run(self, **kwargs):
            process("variant")
            return super().run(**kwargs)

    service.engine = Engine()
    worker = JobWorker(analysis_service=busy("analysis"), generation_service=busy("paper"),
                       variant_service=service)
    try:
        worker.start()
        assert done.wait(5)
    finally:
        worker.stop()
    assert order == ["analysis", "paper", "variant", "analysis"]
    recovered = service.repo.get_job(job["job_id"])
    assert recovered["execution_no"] == 2
    assert service.read_markdown(recovered) == b"verified"
