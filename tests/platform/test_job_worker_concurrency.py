from __future__ import annotations

import shutil
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from backend.application.analysis_service import AnalysisService, JobCreateInput
from backend.application.audit_service import AuditService
from backend.application.job_worker import JobWorker
from backend.application.project_state_service import ProjectStateService
from backend.application.workflows import AnalysisWorkflow
from backend.infrastructure.db import Database
from backend.infrastructure.repositories import AnalysisRepository, AuditRepository, PaperRepository
from backend.infrastructure.storage import LocalFileStorage


class _CountingRunner:
    """带锁的 Fake legacy_runner，用于并发压测：统计调用数与被消费的 student_id 集合。

    充当 AnalysisWorkflow(legacy_runner=...) 中的 legacy_runner 角色，
    其 run() 返回 dict（与 tests/platform/test_analysis_service._FakeRunner 一致）。
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.calls = 0
        self.consumed: list[str] = []
        self.mock_mode = False

    def run(self, payload):
        with self._lock:
            self.calls += 1
            self.consumed.append(payload.get("student_id"))
        # 模拟一点处理耗时，放大并发竞争窗口
        time.sleep(0.01)
        return {
            "student_id": payload.get("student_id"),
            "input_mode": payload.get("input_mode"),
            "question_analysis": [],
            "answer_trace": [],
        }


def _build_service(tmp_dir: Path) -> tuple[AnalysisService, AnalysisRepository, _CountingRunner]:
    db = Database(tmp_dir / "app.db")
    repo = AnalysisRepository(db)
    paper_repo = PaperRepository(db)
    audit = AuditService(AuditRepository(db))
    storage = LocalFileStorage(tmp_dir / "storage")
    runner = _CountingRunner()
    state_service = ProjectStateService(paper_repo=paper_repo, audit_service=audit)
    # AnalysisWorkflow 会把 legacy_runner.run() 的 dict 结果包成 AnalysisWorkflowResult
    workflow = AnalysisWorkflow(legacy_runner=runner)
    service = AnalysisService(
        repo=repo, paper_repo=paper_repo, storage=storage, audit=audit, runner=workflow,
        state_service=state_service,
    )
    return service, repo, runner


def _seed_jobs(service: AnalysisService, count: int, created_by: int = 1) -> list[str]:
    """创建 count 个任务，返回 job_id 列表。"""
    job_ids: list[str] = []
    for i in range(count):
        job_id = service.create_job(
            request=JobCreateInput(
                student_id=f"S{i:03d}",
                input_mode="paper_same_page",
                vision_profile=None,
                text_profile=None,
                pre_split_questions=[],
                selected_answer_blocks=[],
            ),
            upload_groups={"combined_files": [(f"c{i}.png", b"x", "image/png")]},
            created_by=created_by,
        )
        job_ids.append(job_id)
    return job_ids


@contextmanager
def _workspace_temp_dir():
    root = Path.cwd() / "outputs" / "test_runtime"
    tmp_dir = root / f"worker_concurrency_{uuid.uuid4().hex}"
    tmp_dir.mkdir(parents=True, exist_ok=False)
    try:
        yield tmp_dir
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _drain(worker: JobWorker, timeout: float = 10.0) -> None:
    """启动 worker 跑到队列空，再停止。"""
    worker.start()
    deadline = time.time() + timeout
    while time.time() < deadline:
        time.sleep(0.05)
    worker.stop(timeout=5.0)


def test_concurrency_one_matches_legacy_behavior() -> None:
    """concurrency=1 时，worker 行为与改造前单线程一致：串行处理全部任务。"""
    with _workspace_temp_dir() as tmp:
        service, repo, runner = _build_service(tmp)
        job_ids = _seed_jobs(service, 5)
        worker = JobWorker(analysis_service=service, poll_sec=0.2, concurrency=1)
        _drain(worker, timeout=10.0)
        assert runner.calls == 5
        assert sorted(runner.consumed) == [f"S{i:03d}" for i in range(5)]
        # 全部成功
        for jid in job_ids:
            assert repo.get_job(jid)["status"] == "succeeded"


def test_concurrency_four_no_duplicate_consumption() -> None:
    """concurrency=4 下 20 个任务，每个恰好被消费一次，无重复无丢失。"""
    with _workspace_temp_dir() as tmp:
        service, repo, runner = _build_service(tmp)
        job_ids = _seed_jobs(service, 20)
        worker = JobWorker(analysis_service=service, poll_sec=0.2, concurrency=4)
        _drain(worker, timeout=15.0)

        # 每个 student_id 恰好出现一次（claim 的原子性保证）
        assert runner.calls == 20, f"expected 20 calls, got {runner.calls}"
        assert len(set(runner.consumed)) == 20
        assert sorted(runner.consumed) == [f"S{i:03d}" for i in range(20)]

        # 所有 job 都到终态 succeeded
        for jid in job_ids:
            assert repo.get_job(jid)["status"] == "succeeded"


def test_worker_stop_is_idempotent() -> None:
    with _workspace_temp_dir() as tmp:
        service, _, _ = _build_service(tmp)
        worker = JobWorker(analysis_service=service, poll_sec=0.2, concurrency=2)
        worker.start()
        worker.stop()
        worker.stop()  # 重复 stop 不应报错
