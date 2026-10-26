from __future__ import annotations

import io
import json
import shutil
import time
import uuid
import zipfile
from contextlib import contextmanager
from pathlib import Path

import pytest

from backend.application.analysis_service import AnalysisService, JobCreateInput
from backend.application.audit_service import AuditService
from backend.application.batch_service import BatchService
from backend.application.project_state_service import ProjectStateService
from backend.application.workflows import AnalysisWorkflow
from backend.application.zip_parser import BatchParseError
from backend.infrastructure.db import Database
from backend.infrastructure.repositories import AnalysisRepository, AuditRepository, BatchRepository, PaperRepository
from backend.infrastructure.storage import LocalFileStorage


class _FakeRunner:
    """可控制成功/失败的 legacy_runner，返回 dict（对齐真实契约）。"""

    def __init__(self) -> None:
        self.calls = 0
        self.fail_for: set[str] = set()  # 命中这些 student_id 时抛异常
        self.mock_mode = False

    def run(self, payload):
        self.calls += 1
        if payload.get("student_id") in self.fail_for:
            raise RuntimeError(f"injected failure for {payload.get('student_id')}")
        return {
            "student_id": payload.get("student_id"),
            "input_mode": payload.get("input_mode"),
            "question_analysis": [],
            "answer_trace": [],
        }


def _build(tmp_dir: Path) -> tuple[BatchService, AnalysisService, AnalysisRepository, BatchRepository, _FakeRunner]:
    db = Database(tmp_dir / "app.db")
    analysis_repo = AnalysisRepository(db)
    batch_repo = BatchRepository(db)
    paper_repo = PaperRepository(db)
    audit = AuditService(AuditRepository(db))
    storage = LocalFileStorage(tmp_dir / "storage")
    runner = _FakeRunner()
    state_service = ProjectStateService(paper_repo=paper_repo, audit_service=audit)
    workflow = AnalysisWorkflow(legacy_runner=runner)
    analysis_service = AnalysisService(
        repo=analysis_repo, paper_repo=paper_repo, storage=storage, audit=audit, runner=workflow,
        state_service=state_service,
    )
    batch_service = BatchService(analysis_service=analysis_service, repo=batch_repo)
    return batch_service, analysis_service, analysis_repo, batch_repo, runner


def _make_zip(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


@contextmanager
def _workspace():
    root = Path.cwd() / "outputs" / "test_runtime"
    tmp_dir = root / f"batch_service_{uuid.uuid4().hex}"
    tmp_dir.mkdir(parents=True, exist_ok=False)
    try:
        yield tmp_dir
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _drain_queue(analysis_service: AnalysisService, max_iter: int = 100) -> None:
    """串行消费完队列里所有 queued 任务。"""
    for _ in range(max_iter):
        if not analysis_service.process_next_queued_job():
            break


def test_create_batch_creates_one_job_per_student() -> None:
    with _workspace() as tmp:
        batch_service, analysis_service, analysis_repo, batch_repo, _ = _build(tmp)
        raw = _make_zip({
            "_shared/paper.pdf": b"p",
            "_shared/answer_key.pdf": b"k",
            "20240001/a.jpg": b"1",
            "20240002/a.jpg": b"2",
        })
        result = batch_service.create_batch(zip_bytes=raw, created_by=1)
        assert result.total == 2
        assert len(result.job_ids) == 2
        assert result.effective_mode == "paper_answer_with_key"

        # batch 表头已登记
        head = batch_repo.get_batch(result.batch_id)
        assert head["total"] == 2
        assert head["status"] == "queued"
        # 两个 job 都已创建且为 queued
        jobs = batch_repo.list_jobs(result.batch_id)
        assert {j["student_id"] for j in jobs} == {"20240001", "20240002"}
        assert all(j["status"] == "queued" for j in jobs)


def test_progress_reflects_success_after_drain() -> None:
    with _workspace() as tmp:
        batch_service, analysis_service, _, _, _ = _build(tmp)
        raw = _make_zip({
            "_shared/paper.pdf": b"p",
            "S001/a.jpg": b"1",
            "S002/a.jpg": b"2",
            "S003/a.jpg": b"3",
        })
        result = batch_service.create_batch(zip_bytes=raw, created_by=1)
        _drain_queue(analysis_service)

        progress = batch_service.get_progress(result.batch_id)
        assert progress["total"] == 3
        assert progress["succeeded"] == 3
        assert progress["status"] == "succeeded"
        assert progress["progress"] == 1.0
        assert progress["effective_mode"] == "paper_answer_auto_key"
        assert len(progress["students"]) == 3


def test_progress_partial_when_some_failed() -> None:
    with _workspace() as tmp:
        batch_service, analysis_service, _, _, runner = _build(tmp)
        runner.fail_for = {"S002"}  # S002 注入失败
        raw = _make_zip({
            "_shared/paper.pdf": b"p",
            "S001/a.jpg": b"1",
            "S002/a.jpg": b"2",
            "S003/a.jpg": b"3",
        })
        result = batch_service.create_batch(zip_bytes=raw, created_by=1)
        _drain_queue(analysis_service)

        progress = batch_service.get_progress(result.batch_id)
        assert progress["succeeded"] == 2
        assert progress["failed"] == 1
        assert progress["status"] == "partial"
        failed = [s for s in progress["students"] if s["status"] == "failed"]
        assert len(failed) == 1
        assert failed[0]["student_id"] == "S002"


def test_progress_stays_running_until_all_jobs_finish() -> None:
    with _workspace() as tmp:
        batch_service, analysis_service, _, _, runner = _build(tmp)
        runner.fail_for = {"S001"}
        raw = _make_zip({
            "_shared/paper.pdf": b"p",
            "S001/a.jpg": b"1",
            "S002/a.jpg": b"2",
            "S003/a.jpg": b"3",
        })
        result = batch_service.create_batch(zip_bytes=raw, created_by=1)
        analysis_service.process_next_queued_job()

        progress = batch_service.get_progress(result.batch_id)
        assert progress["failed"] == 1
        assert progress["queued"] == 2
        assert progress["status"] == "running"


def test_retry_failed_then_succeeds() -> None:
    with _workspace() as tmp:
        batch_service, analysis_service, _, _, runner = _build(tmp)
        runner.fail_for = {"S002"}
        raw = _make_zip({
            "_shared/paper.pdf": b"p",
            "S001/a.jpg": b"1",
            "S002/a.jpg": b"2",
        })
        result = batch_service.create_batch(zip_bytes=raw, created_by=1)
        _drain_queue(analysis_service)
        # 第一次有 1 个失败
        assert batch_service.get_progress(result.batch_id)["failed"] == 1

        # 修复 runner 后重试
        runner.fail_for = set()
        retry_info = batch_service.retry_failed(batch_id=result.batch_id, actor_user_id=1)
        assert retry_info["retried"] == 1
        _drain_queue(analysis_service)

        progress = batch_service.get_progress(result.batch_id)
        assert progress["failed"] == 0
        assert progress["succeeded"] == 2


def test_cancel_pending_only_cancels_queued() -> None:
    with _workspace() as tmp:
        batch_service, analysis_service, _, _, _ = _build(tmp)
        raw = _make_zip({
            "_shared/paper.pdf": b"p",
            "S001/a.jpg": b"1",
            "S002/a.jpg": b"2",
            "S003/a.jpg": b"3",
        })
        result = batch_service.create_batch(zip_bytes=raw, created_by=1)
        # 先消费一个，剩下两个 queued
        analysis_service.process_next_queued_job()

        cancel_info = batch_service.cancel_pending(batch_id=result.batch_id)
        assert cancel_info["canceled"] == 2

        progress = batch_service.get_progress(result.batch_id)
        statuses = {s["status"] for s in progress["students"]}
        assert statuses == {"succeeded", "canceled"}
        assert progress["status"] == "partial"


def test_cancel_pending_marks_batch_canceled_when_no_job_started() -> None:
    with _workspace() as tmp:
        batch_service, _, _, _, _ = _build(tmp)
        raw = _make_zip({
            "_shared/paper.pdf": b"p",
            "S001/a.jpg": b"1",
            "S002/a.jpg": b"2",
        })
        result = batch_service.create_batch(zip_bytes=raw, created_by=1)

        cancel_info = batch_service.cancel_pending(batch_id=result.batch_id)
        assert cancel_info["canceled"] == 2

        progress = batch_service.get_progress(result.batch_id)
        assert progress["canceled"] == 2
        assert progress["status"] == "canceled"
        assert progress["progress"] == 1.0


def test_invalid_zip_raises_parse_error() -> None:
    with _workspace() as tmp:
        batch_service, _, _, _, _ = _build(tmp)
        with pytest.raises(BatchParseError):
            batch_service.create_batch(zip_bytes=b"not a zip", created_by=1)


def test_get_progress_unknown_batch_raises() -> None:
    with _workspace() as tmp:
        batch_service, _, _, _, _ = _build(tmp)
        with pytest.raises(KeyError, match="batch not found"):
            batch_service.get_progress("bt_nonexistent")


def test_explicit_input_mode_overrides_inference() -> None:
    with _workspace() as tmp:
        batch_service, _, _, _, _ = _build(tmp)
        # 没有 _shared，默认推断为 paper_same_page；但显式指定 paper_answer_with_key
        raw = _make_zip({"S001/a.jpg": b"1"})
        result = batch_service.create_batch(
            zip_bytes=raw, created_by=1, input_mode="paper_answer_with_key",
        )
        assert result.effective_mode == "paper_answer_with_key"


def test_preparing_later_student_failure_does_not_publish_batch(tmp_path, monkeypatch):
    batch, service, repo, batch_repo, _ = _build(tmp_path)
    original = service.storage.save_job_file
    calls = 0
    def save(**kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("disk write failed")
        return original(**kwargs)
    monkeypatch.setattr(service.storage, "save_job_file", save)
    try:
        with pytest.raises(OSError, match="disk write failed"):
            batch.create_batch(zip_bytes=_make_zip({"S1/a.png": b"a", "S2/a.png": b"b"}), created_by=1)
        assert repo.list_jobs(limit=20) == []
        assert batch_repo.list_batch_ids(created_by=1, limit=20) == []
        assert list(service.storage.root.rglob("*.png")) == []
    finally:
        repo.db.close()


def test_batch_link_failure_rolls_back_all_students(tmp_path, monkeypatch):
    batch, service, repo, batch_repo, _ = _build(tmp_path)
    original = batch_repo.add_job
    calls = 0
    def add(**kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("link failed")
        return original(**kwargs)
    monkeypatch.setattr(batch_repo, "add_job", add)
    try:
        with pytest.raises(RuntimeError, match="link failed"):
            batch.create_batch(zip_bytes=_make_zip({"S1/a.png": b"a", "S2/a.png": b"b"}), created_by=1)
        assert repo.list_jobs(limit=20) == []
        assert batch_repo.list_batch_ids(created_by=1, limit=20) == []
        assert list(service.storage.root.rglob("*.png")) == []
    finally:
        repo.db.close()


def test_same_page_batch_matches_real_input_contract(tmp_path):
    from demo.service import DemoService
    batch, service, repo, _, _ = _build(tmp_path)
    try:
        result = batch.create_batch(zip_bytes=_make_zip({"S1/a.png": b"image"}), created_by=1)
        job = service.get_job(result.job_ids[0])
        payload = service._build_demo_payload(payload_meta=job["payload"], job_files=repo.list_job_files(job["job_id"]))
        validated = DemoService.__new__(DemoService)._validate_input(payload)
        assert validated[1] == "paper_same_page"
        assert payload["combined_files"] and not payload["answer_sheet_files"]
    finally:
        repo.db.close()


@pytest.mark.parametrize("student_count", [10, 100, 500])
def test_summary_query_count_is_constant(tmp_path, student_count):
    batch, service, repo, _, _ = _build(tmp_path)
    try:
        created = batch.create_batch(zip_bytes=_make_zip({f"S{i}/a.png": b"image" for i in range(student_count)}), created_by=1)
        for job_id in created.job_ids:
            repo.save_job_result(job_id=job_id, result={"questions": [{"question_id": "q1", "score": 5, "max_score": 10}]})
            repo.mark_job_succeeded(job_id, stage_logs=[])
        queries = []
        repo.db.conn.set_trace_callback(lambda sql: queries.append(sql) if sql.lstrip().upper().startswith("SELECT") else None)
        started = time.perf_counter()
        summary = batch.build_summary(created.batch_id)
        elapsed_ms = (time.perf_counter() - started) * 1000
        repo.db.conn.set_trace_callback(None)
        assert summary["overall"]["average_score"] == 5
        assert len(queries) <= 3
        response_bytes = len(json.dumps({"ok": True, "data": summary}, ensure_ascii=False,
                                       separators=(",", ":")).encode("utf-8"))
        print(json.dumps({"students": student_count, "business_sql": len(queries),
                          "response_bytes": response_bytes, "summary_ms": round(elapsed_ms, 3)}))
    finally:
        repo.db.close()
