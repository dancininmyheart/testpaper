from __future__ import annotations

import base64
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from backend.application.audit_service import AuditService
from backend.application.paper_service import PaperService
from backend.application.project_state_service import ProjectStateService
from backend.application.workflows import AnalysisWorkflowResult
from backend.infrastructure.repositories import AnalysisRepository, PaperRepository
from backend.infrastructure.security import make_job_id
from backend.infrastructure.storage import LocalFileStorage, StoredFile
from demo.service import _build_export_payload, _build_export_pdf_bytes


def _mime_guess(file_name: str, content_type: str | None) -> str:
    if isinstance(content_type, str) and content_type.strip():
        return content_type.strip()
    suffix = Path(file_name).suffix.lower()
    if suffix in {".jpg", ".jpeg"}:
        return "image/jpeg"
    if suffix == ".png":
        return "image/png"
    if suffix == ".webp":
        return "image/webp"
    if suffix == ".bmp":
        return "image/bmp"
    if suffix in {".tif", ".tiff"}:
        return "image/tiff"
    if suffix == ".pdf":
        return "application/pdf"
    return "application/octet-stream"


def _encode_data_url(*, content: bytes, mime: str) -> str:
    encoded = base64.b64encode(content).decode("ascii")
    return f"data:{mime};base64,{encoded}"


@dataclass
class JobCreateInput:
    student_id: str
    input_mode: str
    vision_profile: str | None
    text_profile: str | None
    pre_split_questions: list[dict[str, Any]]
    selected_answer_blocks: list[dict[str, Any]]


@dataclass(frozen=True)
class PreparedAnalysisJob:
    job_id: str
    student_id: str
    input_mode: str
    payload: dict[str, Any]
    created_by: int
    paper_project_id: str | None
    files: tuple[StoredFile, ...]


logger = logging.getLogger(__name__)


class AnalysisService:
    def __init__(
        self,
        *,
        repo: AnalysisRepository,
        paper_repo: PaperRepository,
        storage: LocalFileStorage,
        audit: AuditService,
        runner: AnalysisRunner,
        state_service: ProjectStateService,
        paper_service: PaperService | None = None,
    ):
        self.repo = repo
        self.paper_repo = paper_repo
        self.paper_service = paper_service
        self.storage = storage
        self.audit = audit
        self.runner = runner
        self.state_service = state_service

    @staticmethod
    def _validate_input_mode(value: str) -> str:
        mode = (value or "").strip()
        allowed = {"paper_answer_with_key", "paper_answer_auto_key", "paper_same_page", "pre_split_questions"}
        if mode not in allowed:
            raise ValueError(
                "input_mode must be paper_answer_with_key | paper_answer_auto_key | paper_same_page | pre_split_questions"
            )
        return mode

    def prepare_job(
        self, *, request: JobCreateInput,
        upload_groups: dict[str, list[tuple[str, bytes, str | None]]],
        created_by: int, job_id: str | None = None,
        paper_project_id: str | None = None,
        payload_overrides: dict[str, Any] | None = None,
    ) -> PreparedAnalysisJob:
        student_id = (request.student_id or "").strip()
        if not student_id:
            raise ValueError("student_id is required")
        input_mode = self._validate_input_mode(request.input_mode)
        payload = {
            "student_id": student_id, "input_mode": input_mode,
            "vision_profile": request.vision_profile or "",
            "text_profile": request.text_profile or "",
            "pre_split_questions": request.pre_split_questions,
            "selected_answer_blocks": request.selected_answer_blocks,
        }
        payload.update(payload_overrides or {})
        payload = json.loads(json.dumps(payload, ensure_ascii=False))
        job_id = job_id or make_job_id()
        saved_files: list[StoredFile] = []
        try:
            for category, files in upload_groups.items():
                for index, (file_name, content, content_type) in enumerate(files, start=1):
                    saved_files.append(self.storage.save_job_file(
                        job_id=job_id, category=category, original_name=file_name,
                        content=content, content_type=content_type, index=index,
                    ))
        except BaseException:
            self.storage.delete_files(item.local_path for item in saved_files)
            raise
        return PreparedAnalysisJob(job_id, student_id, input_mode, payload,
                                   created_by, paper_project_id, tuple(saved_files))

    def publish_prepared_job(self, prepared: PreparedAnalysisJob) -> str:
        with self.repo.db.transaction():
            self.repo.create_job(
                job_id=prepared.job_id, student_id=prepared.student_id,
                input_mode=prepared.input_mode, payload=prepared.payload,
                created_by=prepared.created_by, paper_project_id=prepared.paper_project_id,
            )
            for saved in prepared.files:
                self.repo.add_job_file(
                    job_id=prepared.job_id, category=saved.category,
                    file_name=saved.file_name, local_path=saved.local_path,
                    content_type=saved.content_type, size_bytes=saved.size_bytes,
                )
            self.audit.log(
                actor_user_id=prepared.created_by, action="analysis_job_created",
                target_type="analysis_job", target_id=prepared.job_id,
                detail={"student_id": prepared.student_id, "input_mode": prepared.input_mode,
                        "file_count": len(prepared.files)},
            )
        return prepared.job_id

    def discard_prepared_job(self, prepared: PreparedAnalysisJob) -> None:
        # A caller may see a failure after a successful commit; never remove live inputs.
        if self.repo.get_job(prepared.job_id) is None:
            self.storage.delete_files(item.local_path for item in prepared.files)

    def create_job(
        self, *, request: JobCreateInput,
        upload_groups: dict[str, list[tuple[str, bytes, str | None]]], created_by: int,
    ) -> str:
        prepared = self.prepare_job(request=request, upload_groups=upload_groups, created_by=created_by)
        try:
            return self.publish_prepared_job(prepared)
        except BaseException:
            self.discard_prepared_job(prepared)
            raise

    def list_jobs(self, *, role: str, user_id: int, limit: int) -> list[dict[str, Any]]:
        if role == "admin":
            return self.repo.list_jobs(limit=limit, created_by=None)
        return self.repo.list_jobs(limit=limit, created_by=user_id)

    def get_job(self, job_id: str) -> dict[str, Any]:
        job = self.repo.get_job(job_id)
        if job is None:
            raise KeyError("job not found")
        return job

    def retry_job(self, *, job_id: str, actor_user_id: int) -> dict[str, Any]:
        with self.repo.db.transaction():
            job = self.get_job(job_id)
            if job.get("paper_project_id") or (job.get("payload") or {}).get("_paper_project_id"):
                raise ValueError("project jobs must be retried through project commands")
            if not self.repo.retry_job(job_id):
                raise ValueError("only failed/canceled job can be retried")
            self.audit.log(actor_user_id=actor_user_id, action="analysis_job_retried",
                           target_type="analysis_job", target_id=job_id, detail={})
            return self.get_job(job_id)

    def recover_stale_running_jobs(self) -> int:
        return sum(self._fail_claimed_job(job, "WORKER_INTERRUPTED: previous worker stopped before completion")
                   for job in self.repo.list_running_jobs())

    def _fail_claimed_job(self, job: dict[str, Any], message: str) -> bool:
        job_id = str(job["job_id"])
        attempt = int(job["attempt_count"])
        payload = job.get("payload") or {}
        project_id = job.get("paper_project_id") or payload.get("_paper_project_id")
        with self.repo.db.transaction():
            if not self.repo.mark_job_failed(job_id, error_message=message, expected_attempt_count=attempt):
                return False
            try:
                with self.repo.db.transaction():
                    self.audit.log(
                        actor_user_id=None, action="analysis_job_failed",
                        target_type="analysis_job", target_id=job_id,
                        detail={"project_id": project_id, "attempt_count": attempt},
                    )
            except Exception:
                logger.exception("Could not audit job failure job=%s project=%s attempt=%s", job_id, project_id, attempt)
            if project_id:
                try:
                    with self.repo.db.transaction():
                        project = self.paper_repo.get_project(project_id)
                        if project and project.get("status") != "error":
                            remaining = self.repo.db.query_one(
                                "SELECT COUNT(*) AS count FROM analysis_jobs WHERE paper_project_id=? AND status IN ('queued','running')",
                                (project_id,),
                            )["count"]
                            if remaining == 0:
                                student_failure = (
                                    payload.get("_paper_questions")
                                    and payload.get("_stage_type") != "generate_answers"
                                    and project.get("status") in {"recognizing", "generating_answers"}
                                    and not message.startswith("WORKER_INTERRUPTED")
                                )
                                target = "ready" if student_failure else "error"
                                self.state_service.transition(project_id, target, actor_user_id=None, error_message=message)
                except Exception:
                    logger.exception("Could not update project after job failure job=%s project=%s attempt=%s", job_id, project_id, attempt)
        return True

    def _build_demo_payload(
        self,
        *,
        payload_meta: dict[str, Any],
        job_files: Iterable[dict[str, Any]],
    ) -> dict[str, Any]:
        payload = {
            "student_id": str(payload_meta.get("student_id") or ""),
            "input_mode": str(payload_meta.get("input_mode") or ""),
            "vision_profile": str(payload_meta.get("vision_profile") or ""),
            "text_profile": str(payload_meta.get("text_profile") or ""),
            "pre_split_questions": payload_meta.get("pre_split_questions") or [],
            "selected_answer_blocks": payload_meta.get("selected_answer_blocks") or [],
            "paper_files": [],
            "answer_sheet_files": [],
            "combined_files": [],
            "answer_key_files": [],
        }
        by_category: dict[str, list[dict[str, Any]]] = {
            "paper_files": [],
            "answer_sheet_files": [],
            "combined_files": [],
            "answer_key_files": [],
        }
        for file_info in job_files:
            category = str(file_info.get("category") or "")
            if category not in by_category:
                continue
            file_name = str(file_info.get("file_name") or "upload.bin")
            local_path = str(file_info.get("local_path") or "")
            if not local_path:
                continue
            content = self.storage.read_bytes(local_path)
            mime = _mime_guess(file_name=file_name, content_type=file_info.get("content_type"))
            by_category[category].append(
                {
                    "name": file_name,
                    "data_url": _encode_data_url(content=content, mime=mime),
                }
            )
        payload.update(by_category)
        for key in ("_paper_reference_answers", "_pre_injected_reference_answers"):
            if isinstance(payload_meta.get(key), list):
                payload[key] = [dict(item) for item in payload_meta[key] if isinstance(item, dict)]
        if isinstance(payload_meta.get("_stage_type"), str):
            payload["_stage_type"] = payload_meta["_stage_type"]
        for category in by_category:
            if payload[category]:
                continue
            raw_items = payload_meta.get(category)
            if isinstance(raw_items, list):
                payload[category] = [item for item in raw_items if isinstance(item, dict)]
        return payload

    def process_next_queued_job(self) -> bool:
        job = self.repo.claim_next_queued_job()
        if job is None:
            return False
        job_id = str(job["job_id"])
        payload_meta = job.get("payload")
        if not isinstance(payload_meta, dict):
            payload_meta = {}
        paper_project_id = job.get("paper_project_id") or payload_meta.get("_paper_project_id")
        is_paper_extraction = bool(paper_project_id) and not payload_meta.get("_paper_questions")
        is_student_via_paper = bool(paper_project_id) and bool(payload_meta.get("_paper_questions"))
        _stage_type = str(payload_meta.get("_stage_type", "") or "")
        is_reference_generation = is_student_via_paper and _stage_type == "generate_answers"
        _mock_was_enabled = False
        # Legacy-specific touch-point (DemoService-only attributes). See TODO
        # above — this should move into the legacy adapter once the v2 path no
        # longer relies on DemoService.
        legacy_runner: Any = self.runner

        try:
            files = self.repo.list_job_files(job_id)
            if paper_project_id and self.paper_repo.get_project(paper_project_id) is None:
                raise ValueError("project not found")
            if is_paper_extraction:
                if isinstance(payload_meta.get("paper_files"), list):
                    demo_payload = self._build_demo_payload(payload_meta=payload_meta, job_files=files)
                    demo_payload["_paper_project_id"] = paper_project_id
                else:
                    demo_payload = self.paper_service.build_payload_for_extraction(
                        paper_project_id,
                        vision_profile=payload_meta.get("vision_profile", ""),
                        text_profile=payload_meta.get("text_profile", ""),
                    )
            else:
                demo_payload = self._build_demo_payload(payload_meta=payload_meta, job_files=files)
                if is_student_via_paper:
                    demo_payload["_paper_project_id"] = paper_project_id
                    demo_payload["_skip_extraction"] = True

                    if is_reference_generation:
                        # Generate reference answers: skip extraction but NOT reference generation
                        demo_payload["_skip_reference_generation"] = False
                        # Ensure paper files + answer key files are loaded
                        if payload_meta.get("_paper_questions"):
                            demo_payload["_paper_questions"] = list(payload_meta["_paper_questions"])
                    else:
                        # Standard student analysis: skip everything
                        demo_payload["_skip_reference_generation"] = True
                        if payload_meta.get("_paper_questions"):
                            demo_payload["_paper_questions"] = list(payload_meta["_paper_questions"])
                        if payload_meta.get("_paper_reference_answers"):
                            demo_payload["_paper_reference_answers"] = list(payload_meta["_paper_reference_answers"])

            # Paper project jobs must run real (non-mock) analysis.
            # TODO: this block touches DemoService-specific attributes
            # (mock_mode/profile/config_path/text_profile_name). It should move
            # into the legacy adapter once the v2 path no longer relies on
            # DemoService; until then we duck-type through Any to avoid
            # tightening the AnalysisRunner protocol beyond what both paths
            # actually share.
            if (is_paper_extraction or is_student_via_paper) and getattr(legacy_runner, 'mock_mode', False):
                _mock_was_enabled = True
                legacy_runner.mock_mode = False
                # Self-heal: ensure profile is loaded (initially None when mock_mode=True)
                if getattr(legacy_runner, 'profile', None) is None:
                    from llm_knowledge_tagger import _load_llm_profile  # type: ignore[import-untyped]
                    try:
                        loaded = _load_llm_profile(legacy_runner.config_path, None)
                        legacy_runner.profile = loaded
                        legacy_runner.text_profile = loaded
                        # Try loading dedicated text profile
                        text_name = getattr(legacy_runner, 'text_profile_name', '') or 'text_analysis'
                        try:
                            legacy_runner.text_profile = _load_llm_profile(legacy_runner.config_path, text_name)
                        except Exception:
                            pass  # fallback: text_profile = profile is fine
                    except Exception as exc:
                        print(f"[paper_project] failed to load llm profile: {exc}")

            workflow_result = self.runner.run(demo_payload)
            result = workflow_result.result
            if not isinstance(result, dict):
                raise RuntimeError("runner result is not object")

            stage_logs = workflow_result.stage_logs

            with self.repo.db.transaction():
                attempt = int(job["attempt_count"])
                if not self.repo.is_current_attempt(job_id, attempt):
                    return True
                if paper_project_id and self.paper_repo.get_project(paper_project_id) is None:
                    raise ValueError("project not found")
                if is_paper_extraction:
                    self.paper_service.ingest_extraction_result(
                        project_id=paper_project_id,
                        questions=result.get("question_analysis", []) or result.get("structured_questions_full", []),
                        reference_answers=result.get("reference_answers", []),
                        answer_key_source=result.get("answer_key_source", ""),
                    )
                elif is_reference_generation:
                    self.paper_repo.save_reference_answers(project_id=paper_project_id,
                                                           answers=result.get("reference_answers", []))
                    self.state_service.transition(paper_project_id, "review_answers", actor_user_id=None,
                                                  answer_key_source=result.get("answer_key_source", ""))
                else:
                    self.repo.save_job_result(job_id=job_id, result=result)
                self.repo.mark_job_succeeded(job_id, stage_logs=stage_logs, expected_attempt_count=attempt)
                if is_student_via_paper and not is_reference_generation:
                    self.paper_repo.increment_project_student_count(paper_project_id)
                    remaining = self.repo.db.query_one(
                        "SELECT COUNT(*) AS count FROM analysis_jobs WHERE paper_project_id=? AND status IN ('queued','running')",
                        (paper_project_id,),
                    )["count"]
                    project = self.paper_repo.get_project(paper_project_id)
                    if remaining == 0 and project and project.get("status") == "recognizing":
                        self.state_service.transition(paper_project_id, "ready", actor_user_id=None)
                self.audit.log(
                    actor_user_id=None, action="analysis_job_succeeded",
                    target_type="analysis_job", target_id=job_id,
                    detail={"project_id": paper_project_id, "attempt_count": attempt},
                )
        except Exception as exc:
            self._fail_claimed_job(job, str(exc))
        finally:
            if _mock_was_enabled:
                legacy_runner.mock_mode = True
        return True

    def get_report(self, job_id: str) -> dict[str, Any]:
        job = self.get_job(job_id)
        if job["status"] != "succeeded":
            raise ValueError("job is not succeeded")
        result = self.repo.get_job_result(job_id)
        if not isinstance(result, dict):
            raise ValueError("result not found")
        return result

    def build_report_json_download(self, job_id: str) -> tuple[str, bytes]:
        job = self.get_job(job_id)
        result = self.get_report(job_id)
        payload = _build_export_payload(job.get("payload") or {}, result)
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        student_id = result.get("student_id") if isinstance(result.get("student_id"), str) else "unknown"
        filename = f"analysis_export_{student_id}_{job_id[:8]}.json"
        return filename, body

    def build_report_pdf_download(self, job_id: str) -> tuple[str, bytes]:
        job = self.get_job(job_id)
        result = self.get_report(job_id)
        body = _build_export_pdf_bytes(job.get("payload") or {}, result)
        student_id = result.get("student_id") if isinstance(result.get("student_id"), str) else "unknown"
        filename = f"analysis_report_{student_id}_{job_id[:8]}.pdf"
        return filename, body
