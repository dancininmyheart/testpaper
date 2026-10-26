import subprocess
import sys
from threading import Event
from types import SimpleNamespace

from backend.application.job_worker import JobWorker
from test_job_publication import service, request_model


def test_stop_timeout_keeps_running_threads_and_blocks_restart(service):
    started, release = Event(), Event()
    def run(_):
        started.set()
        assert release.wait(5)
        return SimpleNamespace(result={}, stage_logs=[])
    service.runner = SimpleNamespace(run=run)
    service.create_job(request=request_model(), created_by=1, upload_groups={})
    worker = JobWorker(analysis_service=service)
    try:
        worker.start()
        assert started.wait(2)
        assert worker.stop(timeout=0.01) is False
        assert worker._threads and worker._threads[0].is_alive()
        import pytest
        with pytest.raises(RuntimeError):
            worker.start()
    finally:
        release.set()
        worker.stop(timeout=5)


def test_worker_keeps_polling_after_unexpected_error(service, monkeypatch):
    recovered = Event()
    calls = 0
    def process():
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("temporary database problem")
        recovered.set()
        return False
    monkeypatch.setattr(service, "process_next_queued_job", process)
    worker = JobWorker(analysis_service=service, poll_sec=0.5)
    try:
        worker.start()
        assert recovered.wait(3)
        assert calls >= 2
    finally:
        worker.stop()


def test_worker_ownership_excludes_other_process(tmp_path):
    from backend.infrastructure.worker_ownership import WorkerOwnership
    path = tmp_path / "app.db"
    ownership = WorkerOwnership(path)
    assert ownership.acquire()
    script = "from pathlib import Path; from backend.infrastructure.worker_ownership import WorkerOwnership; import sys; lock=WorkerOwnership(Path(sys.argv[1])); acquired=lock.acquire(); lock.release(); sys.exit(1 if acquired else 0)"
    try:
        result = subprocess.run([sys.executable, "-c", script, str(path)], capture_output=True, timeout=10)
        assert result.returncode == 0, result.stderr.decode(errors="replace")
    finally:
        ownership.release()
    result = subprocess.run([sys.executable, "-c", script, str(path)], capture_output=True, timeout=10)
    assert result.returncode == 1, result.stderr.decode(errors="replace")


def test_worker_ownership_is_released_after_process_crash(tmp_path):
    from backend.infrastructure.worker_ownership import WorkerOwnership
    path = tmp_path / "app.db"
    script = "from pathlib import Path; from backend.infrastructure.worker_ownership import WorkerOwnership; import os, sys; lock=WorkerOwnership(Path(sys.argv[1])); assert lock.acquire(); os._exit(9)"
    result = subprocess.run([sys.executable, "-c", script, str(path)], capture_output=True, timeout=10)
    assert result.returncode == 9, result.stderr.decode(errors="replace")
    ownership = WorkerOwnership(path)
    try:
        assert ownership.acquire()
    finally:
        ownership.release()


def test_worker_alternates_two_persistent_queues(service, monkeypatch):
    order = []
    done = Event()
    def analysis():
        order.append("analysis")
        if len(order) >= 4:
            done.set()
        return len(order) < 4
    def generation():
        order.append("generation")
        if len(order) >= 4:
            done.set()
        return len(order) < 4
    monkeypatch.setattr(service, "process_next_queued_job", analysis)
    generated = SimpleNamespace(process_next_queued_job=generation, recover_stale_running_jobs=lambda: 0)
    worker = JobWorker(analysis_service=service, generation_service=generated)
    try:
        worker.start()
        assert done.wait(2)
        assert order[:3] == ["analysis", "generation", "analysis"]
    finally:
        worker.stop()
