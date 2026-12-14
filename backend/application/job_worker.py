from __future__ import annotations

import logging
import threading
import time
from typing import TYPE_CHECKING

from backend.application.analysis_service import AnalysisService
from backend.infrastructure.worker_ownership import WorkerOwnership

if TYPE_CHECKING:
    from backend.application.paper_generation_service import PaperGenerationService
    from backend.application.question_variant_service import QuestionVariantService

logger = logging.getLogger(__name__)


class JobWorker:
    """Bounded consumers sharing one database owner across persistent queues."""

    def __init__(self, *, analysis_service: AnalysisService, poll_sec: float = 2.0,
                 concurrency: int = 1, generation_service: PaperGenerationService | None = None,
                 variant_service: QuestionVariantService | None = None):
        self.analysis_service = analysis_service
        self.generation_service = generation_service
        self.variant_service = variant_service
        self.poll_sec = max(0.5, float(poll_sec))
        self.concurrency = max(1, int(concurrency))
        self._threads: list[threading.Thread] = []
        self._stop = threading.Event()
        self._lifecycle_lock = threading.RLock()
        self._ownership = WorkerOwnership(analysis_service.repo.db.path)

    def _queues(self):
        return [service for service in (self.analysis_service, self.generation_service, self.variant_service)
                if service is not None]

    def start(self) -> None:
        with self._lifecycle_lock:
            if any(thread.is_alive() for thread in self._threads):
                if self._stop.is_set():
                    raise RuntimeError("worker is still stopping")
                return
            if not self._ownership.acquire():
                raise RuntimeError("another worker owns this database")
            self._stop.clear()
            self._threads = []
            try:
                for service in self._queues():
                    service.recover_stale_running_jobs()
                for index in range(self.concurrency):
                    thread = threading.Thread(target=self._worker_loop,
                                              name=f"analysis-job-worker-{index + 1}", daemon=True)
                    thread.start()
                    self._threads.append(thread)
            except BaseException:
                self.stop()
                raise

    def stop(self, timeout: float = 5.0) -> bool:
        with self._lifecycle_lock:
            self._stop.set()
            deadline = time.monotonic() + max(0.0, timeout)
            for thread in self._threads:
                if thread.is_alive() and thread is not threading.current_thread():
                    thread.join(timeout=max(0.0, deadline - time.monotonic()))
            if any(thread.is_alive() for thread in self._threads):
                return False
            self._threads = []
            self._ownership.release()
            return True

    def _worker_loop(self) -> None:
        services = self._queues()
        preferred = 0
        while not self._stop.is_set():
            handled = False
            try:
                for offset in range(len(services)):
                    if self._stop.is_set():
                        break
                    service = services[(preferred + offset) % len(services)]
                    if service.process_next_queued_job():
                        handled = True
                        break
            except Exception:
                logger.exception("Worker operation failed; polling will continue")
            preferred = (preferred + 1) % len(services)
            if not handled:
                self._stop.wait(self.poll_sec)
