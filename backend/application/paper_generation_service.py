from __future__ import annotations

import logging
import json
from pathlib import Path
from typing import Any

from backend.application.audit_service import AuditService
from backend.application.exam_generation_service import ExamGenerationService, adapt_project_questions
from backend.application.project_state_service import ProjectStateService
from backend.domain.errors import ProjectConflict
from backend.infrastructure.repositories import PaperRepository
from backend.infrastructure.repositories.generation import GenerationRepository
from backend.infrastructure.security import make_job_id

logger = logging.getLogger(__name__)


class PaperGenerationService:
    def __init__(self, *, repo: GenerationRepository, paper_repo: PaperRepository,
                 state_service: ProjectStateService, exam_generation_service: ExamGenerationService,
                 audit: AuditService):
        self.repo = repo
        self.paper_repo = paper_repo
        self.state_service = state_service
        self.exam_generation_service = exam_generation_service
        self.audit = audit

    def submit(self, *, project_id: str, actor_user_id: int, host_url: str = "",
               retry_job_id: str | None = None) -> dict[str, Any]:
        observed = self.paper_repo.get_project(project_id)
        if observed is None:
            raise ValueError("project not found")
        active = self.repo.get_active_project_job(project_id)
        if active and retry_job_id is None:
            return active
        if retry_job_id:
            job = self.repo.get_job(retry_job_id)
            if job is None or job["project_id"] != project_id:
                raise ValueError("generation job does not belong to project")
            return self.retry(job_id=retry_job_id, actor_user_id=actor_user_id)
        # Configuration may read local files; keep it outside the database transaction.
        options = self.exam_generation_service.snapshot_options()
        with self.repo.db.transaction():
            active = self.repo.get_active_project_job(project_id)
            if active:
                return active
            project = self.paper_repo.get_project(project_id)
            if project is None:
                raise ValueError("project not found")
            self._require_idle_project(project_id)
            if project["status"] == "error":
                previous = self.repo.get_latest_project_job(project_id)
                if previous is None or previous["status"] not in {"failed", "canceled"}:
                    raise ValueError("project error is not a retryable generation operation")
                return self.retry(job_id=previous["job_id"], actor_user_id=actor_user_id)
            questions = self.paper_repo.get_questions(project_id)
            if not questions:
                raise ValueError("project has no questions to generate from")
            answers = self.paper_repo.get_reference_answers(project_id)
            payload = {"questions": adapt_project_questions(questions, answers),
                       "generation_options": options, "host_url": host_url}
            self.state_service.transition(project_id, "generating_paper", actor_user_id=actor_user_id,
                                          expected_status=str(observed["status"]))
            job_id = make_job_id()
            self.repo.create_job(job_id=job_id, project_id=project_id, created_by=actor_user_id, payload=payload)
            self.audit.log(actor_user_id=actor_user_id, action="paper_generation_submitted",
                           target_type="paper_generation_job", target_id=job_id, detail={"project_id": project_id})
            return self.repo.get_job(job_id)

    def retry(self, *, job_id: str, actor_user_id: int) -> dict[str, Any]:
        with self.repo.db.transaction():
            job = self.repo.get_job(job_id)
            if job is None:
                raise ValueError("generation job not found")
            project_id = job["project_id"]
            project = self.paper_repo.get_project(project_id)
            if project is None:
                raise ValueError("project not found")
            active = self.repo.get_active_project_job(project_id)
            if active:
                if active["job_id"] == job_id:
                    return active
                raise ProjectConflict("another generation job is active")
            self._validate_retryable_job(job, project)
            self.state_service.transition(project_id, "generating_paper", actor_user_id=actor_user_id,
                                          expected_status=str(project["status"]))
            if not self.repo.retry_job(job_id):
                raise ProjectConflict("generation job changed before retry")
            self.audit.log(actor_user_id=actor_user_id, action="paper_generation_retried",
                           target_type="paper_generation_job", target_id=job_id, detail={"project_id": project_id})
            return self.repo.get_job(job_id)

    def can_retry_project(self, project_id: str) -> bool:
        """Read-only UI capability; retry validates again inside its transaction."""
        project = self.paper_repo.get_project(project_id)
        if project is None or project["status"] != "error":
            return False
        job = self.repo.get_latest_project_job(project_id)
        if job is None:
            return False
        try:
            self._validate_retryable_job(job, project)
        except (ValueError, ProjectConflict):
            return False
        return True

    def _validate_retryable_job(self, job: dict[str, Any], project: dict[str, Any]) -> None:
        project_id = job["project_id"]
        if job["status"] not in {"failed", "canceled"}:
            raise ValueError("only failed/canceled generation jobs can be retried")
        self._require_idle_project(project_id)
        if project["status"] == "error":
            transition = self.repo.db.query_one(
                """SELECT detail_json FROM audit_logs WHERE action='project_transition'
                   AND target_type='paper_project' AND target_id=? ORDER BY id DESC LIMIT 1""", (project_id,),
            )
            detail = json.loads(transition["detail_json"]) if transition else {}
            if detail.get("from") != "generating_paper" or detail.get("to") != "error":
                raise ValueError("current project error did not originate from generation")
        if not (job.get("payload") or {}).get("questions") or not self.paper_repo.get_questions(project_id):
            raise ValueError("generation inputs are missing")

    def _require_idle_project(self, project_id: str) -> None:
        if self.paper_repo.count_active_jobs_for_project(project_id):
            raise ProjectConflict("project has active jobs")

    def process_next_queued_job(self) -> bool:
        job = self.repo.claim_next_queued_job()
        if job is None:
            return False
        job_id, project_id, attempt = job["job_id"], job["project_id"], int(job["attempt_count"])
        try:
            if self.paper_repo.get_project(project_id) is None:
                raise ValueError("project not found")
            storage = self.exam_generation_service.storage
            attempt_dir = storage._resolve_under_root(str(
                storage.root / "generated_exams" / project_id / job_id / f"attempt_{attempt}"
            ))
            payload = job.get("payload") or {}
            result = self.exam_generation_service.run_generation(
                project_id=project_id, questions=payload.get("questions") or [], output_dir=attempt_dir,
                generation_options=payload.get("generation_options") or {}, host_url=payload.get("host_url") or "",
            )
            if not result:
                raise ValueError("generation returned no Markdown output")
            markdown_path = Path(result).resolve()
            if not markdown_path.is_relative_to(attempt_dir) or not markdown_path.is_file():
                raise ValueError("generation output is outside its attempt directory or missing")
            pdf_path = markdown_path.with_suffix(".pdf")
            pdf_value = str(pdf_path) if pdf_path.is_file() else ""
            with self.repo.db.transaction():
                if not self.repo.is_current_attempt(job_id, attempt):
                    return True
                self.state_service.transition(project_id, "paper_ready", actor_user_id=None,
                                              expected_status="generating_paper", error_message="")
                self.paper_repo.update_project_data(project_id, generated_paper_path=str(markdown_path),
                                                    generated_paper_pdf_path=pdf_value, generated_paper_error="")
                self.repo.mark_job_succeeded(job_id, expected_attempt_count=attempt)
                self.audit.log(actor_user_id=None, action="paper_generation_succeeded",
                               target_type="paper_generation_job", target_id=job_id,
                               detail={"project_id": project_id, "attempt_count": attempt})
        except Exception as exc:
            self._fail_job(job, str(exc))
        return True

    def _fail_job(self, job: dict[str, Any], message: str) -> bool:
        with self.repo.db.transaction():
            if not self.repo.mark_job_failed(job["job_id"], error_message=message,
                                             expected_attempt_count=int(job["attempt_count"])):
                return False
            try:
                with self.repo.db.transaction():
                    project = self.paper_repo.get_project(job["project_id"])
                    if project:
                        if project["status"] == "generating_paper":
                            self.state_service.transition(job["project_id"], "error", actor_user_id=None,
                                                          expected_status="generating_paper", error_message=message)
                        self.paper_repo.update_project_data(job["project_id"], generated_paper_error=message)
            except Exception:
                logger.exception("Could not update project after generation failure job=%s", job["job_id"])
        return True

    def recover_stale_running_jobs(self) -> int:
        return sum(self._fail_job(job, "WORKER_INTERRUPTED: previous worker stopped before completion")
                   for job in self.repo.list_running_jobs())
