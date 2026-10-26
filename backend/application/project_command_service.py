from __future__ import annotations

from typing import Any
import json

from backend.application.analysis_service import AnalysisService, JobCreateInput
from backend.application.paper_service import PaperService, _encode_data_url, _mime_guess
from backend.application.student_service import StudentService
from backend.domain.errors import ProjectConflict


class ProjectCommandService:
    """Prepare inputs outside transactions; publish jobs with their project state."""

    _TARGETS = {"extract": "extracting", "generate_answers": "generating_answers", "recognize": "recognizing"}
    _STARTS = {"extract": {"draft", "error"},
               "generate_answers": {"ready", "review_answers", "error"},
               "recognize": {"ready", "review_scores", "review_recognition", "error"}}

    def __init__(self, *, paper_service: PaperService, analysis_service: AnalysisService,
                 student_service: StudentService):
        self.paper = paper_service
        self.analysis = analysis_service
        self.students = student_service
        self.repo = paper_service.paper_repo
        self.db = self.repo.db

    @staticmethod
    def _operation(payload: dict[str, Any]) -> str:
        stage = payload.get("_stage_type")
        if stage == "generate_answers":
            return "generate_answers"
        return "recognize" if payload.get("_paper_questions") else "extract"

    def _check(self, project_id: str, operation: str, *, expected_status: str | None = None,
               recovery_job_id: str | None = None) -> dict:
        project = self.repo.get_project(project_id)
        if project is None:
            raise ValueError("project not found")
        status = project["status"]
        if expected_status is not None and status != expected_status:
            raise ProjectConflict("project status changed; refresh and retry")
        if status not in self._STARTS[operation]:
            raise ValueError(f"project status {status} does not allow {operation}")
        if self.repo.count_active_jobs_for_project(project_id):
            raise ProjectConflict("project already has active jobs")
        if status == "error":
            transition = self.db.query_one(
                "SELECT detail_json FROM audit_logs WHERE target_type='paper_project' AND target_id=? AND action='project_transition' ORDER BY id DESC LIMIT 1",
                (project_id,),
            )
            detail = json.loads(transition["detail_json"]) if transition else {}
            if detail.get("from") != self._TARGETS[operation] or detail.get("to") != "error":
                raise ValueError("project failure does not match this operation")
            if recovery_job_id is None:
                latest = self.db.query_one(
                    "SELECT job_id FROM analysis_jobs WHERE paper_project_id=? AND status IN ('failed','canceled') ORDER BY updated_at DESC, rowid DESC LIMIT 1",
                    (project_id,),
                )
                recovery_job_id = latest["job_id"] if latest else None
            job = self.analysis.repo.get_job(recovery_job_id) if recovery_job_id else None
            if (not job or job.get("paper_project_id") != project_id or job["status"] not in {"failed", "canceled"}
                    or self._operation(job["payload"]) != operation):
                raise ValueError("project failure does not match this operation")
        if operation != "extract" and not self.repo.get_questions(project_id):
            raise ValueError("reviewed questions are required")
        return project

    def _prepare(self, project_id: str, payload: dict, actor: int, uploads: dict | None = None):
        return self.analysis.prepare_job(
            request=JobCreateInput(
                student_id=payload["student_id"], input_mode=payload["input_mode"],
                vision_profile=payload.get("vision_profile"), text_profile=payload.get("text_profile"),
                pre_split_questions=payload.get("pre_split_questions", []), selected_answer_blocks=[],
            ), upload_groups=uploads or {}, created_by=actor,
            paper_project_id=project_id, payload_overrides=payload,
        )

    def _publish(self, project_id: str, operation: str, status: str, actor: int, prepared: list,
                 *, attach_project_files: bool = False) -> list[str]:
        try:
            with self.db.transaction():
                self._check(project_id, operation, expected_status=status)
                self.paper.state_service.transition(
                    project_id, self._TARGETS[operation], actor_user_id=actor, expected_status=status,
                )
                for item in prepared:
                    self.analysis.publish_prepared_job(item)
                    if attach_project_files:
                        for saved in item.files:
                            self.repo.add_project_file(
                                project_id=project_id, category=saved.category, file_name=saved.file_name,
                                local_path=saved.local_path, content_type=saved.content_type, size_bytes=saved.size_bytes,
                            )
            return [item.job_id for item in prepared]
        except BaseException:
            for item in prepared:
                self.analysis.discard_prepared_job(item)
            raise

    def extract(self, *, project_id: str, actor_user_id: int, **profiles: str) -> str:
        project = self._check(project_id, "extract")
        payload = self.paper.build_payload_for_extraction(project_id, **profiles)
        if not payload.get("paper_files"):
            raise ValueError("paper_files are required before extraction")
        payload["_stage_type"] = "extract"
        item = self._prepare(project_id, payload, actor_user_id)
        return self._publish(project_id, "extract", project["status"], actor_user_id, [item])[0]

    def generate_answers(self, *, project_id: str, actor_user_id: int,
                         answer_key_files: list | None = None, **profiles: str) -> str:
        project = self._check(project_id, "generate_answers")
        payload = self.paper.build_payload_for_answer_generation(project_id, **profiles)
        uploads = {"answer_key_files": answer_key_files} if answer_key_files else {}
        if answer_key_files:
            payload["answer_key_files"].extend(
                {"name": name, "data_url": _encode_data_url(content=data, mime=_mime_guess(name, mime))}
                for name, data, mime in answer_key_files
            )
            payload["input_mode"] = "paper_answer_with_key"
        item = self._prepare(project_id, payload, actor_user_id, uploads)
        return self._publish(project_id, "generate_answers", project["status"], actor_user_id, [item],
                             attach_project_files=True)[0]

    def analyze_students(self, *, project_id: str, actor_user_id: int, student_ids: list[str],
                         answer_sheet_files: list, assessment_time: str | None = None, **profiles: str) -> list[str]:
        from backend.application.learning_aggregation import timestamp
        from backend.infrastructure.repositories import now_iso
        if assessment_time is not None and timestamp(assessment_time, require_timezone=True) is None:
            raise ValueError("assessment_time must be an ISO-8601 timestamp with a timezone")
        submission_time = now_iso()
        if assessment_time is not None and timestamp(assessment_time) > timestamp(submission_time):
            raise ValueError("assessment_time cannot be in the future")
        project = self._check(project_id, "recognize")
        if not student_ids or len(set(student_ids)) != len(student_ids):
            raise ValueError("unique student_ids are required")
        if not answer_sheet_files:
            raise ValueError("answer_sheet_files required")
        for student_id in student_ids:
            self.students.require_student(student_id=student_id, actor_user_id=project["created_by"])
        prepared = []
        try:
            for student_id in student_ids:
                payload = self.paper.build_student_payload_override(project_id, student_id, [], **profiles)
                payload["_stage_type"] = "recognize"
                payload["submission_time"] = submission_time
                if assessment_time is not None:
                    payload["assessment_time"] = timestamp(assessment_time).isoformat()
                prepared.append(self._prepare(project_id, payload, actor_user_id,
                                              {"answer_sheet_files": answer_sheet_files}))
        except BaseException:
            for item in prepared:
                self.analysis.discard_prepared_job(item)
            raise
        return self._publish(project_id, "recognize", project["status"], actor_user_id, prepared)

    def retry_job(self, *, job_id: str, actor_user_id: int) -> dict:
        job = self.analysis.get_job(job_id)
        project_id = job.get("paper_project_id") or job["payload"].get("_paper_project_id")
        if not project_id:
            return self.analysis.retry_job(job_id=job_id, actor_user_id=actor_user_id)
        if job["status"] not in {"failed", "canceled"}:
            raise ValueError("only failed/canceled job can be retried")
        operation = self._operation(job["payload"])
        project = self._check(project_id, operation, recovery_job_id=job_id)
        files = self.analysis.repo.list_job_files(job_id)
        for file in files:
            self.paper.storage.read_bytes(file["local_path"])
        if operation == "extract":
            payload = self.paper.build_payload_for_extraction(project_id)
            if not payload.get("paper_files"):
                raise ValueError("paper_files required")
        elif operation == "recognize":
            self.students.require_student(student_id=job["student_id"], actor_user_id=project["created_by"])
            if not any(f["category"] == "answer_sheet_files" for f in files) and not job["payload"].get("answer_sheet_files"):
                raise ValueError("answer_sheet_files required")
        with self.db.transaction():
            self._check(project_id, operation, expected_status=project["status"], recovery_job_id=job_id)
            current = self.analysis.get_job(job_id)
            if current["status"] != job["status"] or current["attempt_count"] != job["attempt_count"]:
                raise ProjectConflict("job changed; refresh and retry")
            self.paper.state_service.transition(project_id, self._TARGETS[operation],
                                                actor_user_id=actor_user_id, expected_status=project["status"])
            if not self.analysis.repo.retry_job(job_id):
                raise ProjectConflict("job changed; refresh and retry")
            self.paper.audit.log(actor_user_id=actor_user_id, action="analysis_job_retried",
                                 target_type="analysis_job", target_id=job_id, detail={"project_id": project_id})
        return self.analysis.get_job(job_id)

    def reset_to_ready(self, *, project_id: str, actor_user_id: int) -> None:
        with self.db.transaction():
            project = self.repo.get_project_access(project_id)
            if project is None:
                raise ValueError("project not found")
            if self.repo.count_active_jobs_for_project(project_id):
                raise ProjectConflict("project has active jobs")
            if project["status"] != "paper_ready":
                raise ValueError("only a finished generated paper can be reopened")
            self.paper.state_service.transition(project_id, "ready", actor_user_id=actor_user_id,
                                                expected_status="paper_ready")
