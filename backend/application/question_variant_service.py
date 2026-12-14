from __future__ import annotations

import base64
import hashlib
import io
import json
import logging
import re
from collections.abc import Callable
from pathlib import Path

from backend.application.audit_service import AuditService
from backend.domain.errors import ProjectConflict
from backend.infrastructure.ai.q2q import VariantEngine
from backend.infrastructure.repositories.variants import VariantRepository
from backend.infrastructure.security import make_job_id
from backend.infrastructure.storage import LocalFileStorage

logger = logging.getLogger(__name__)


class VariantConfigError(ValueError):
    pass


class QuestionVariantService:
    def __init__(self, *, repo: VariantRepository, storage: LocalFileStorage,
                 audit: AuditService, engine: VariantEngine):
        self.repo = repo
        self.storage = storage
        self.audit = audit
        self.engine = engine

    def submit(self, *, actor_user_id: int, request_id: str, payload: dict,
               project_id: str | None = None, question_id: str | None = None,
               parent_job_id: str | None = None, validate: Callable[[], None] | None = None) -> dict:
        # Re-uploading the same bytes creates a fresh server path. Compare their digest instead.
        content = {k: v for k, v in payload.items() if k != "image_path"}
        identity = json.dumps([project_id, question_id, parent_job_id, content], sort_keys=True)
        digest = hashlib.sha256(identity.encode()).hexdigest()
        try:
            config = self.engine.snapshot()
        except Exception:
            # A replay doesn't require a usable current configuration.
            config = None
        with self.repo.db.transaction():
            previous = self.repo.get_request(actor_user_id, request_id)
            if previous:
                if previous["input_hash"] != digest:
                    raise ProjectConflict("同一请求标识已用于其他改编内容")
                return previous
            if validate is not None:
                validate()
            if config is None or config.get("configuration_error"):
                raise VariantConfigError("单题改编配置不可用")
            job_id = make_job_id()
            self.repo.create_job(job_id=job_id, created_by=actor_user_id, project_id=project_id,
                                 question_id=question_id, parent_job_id=parent_job_id,
                                 request_id=request_id, input_hash=digest, payload=payload, config=config)
            self.audit.log(actor_user_id=actor_user_id, action="question_variant_submitted",
                           target_type="question_variant_job", target_id=job_id,
                           detail={"project_id": project_id, "question_id": question_id,
                                   "parent_job_id": parent_job_id})
            return self.repo.get_job(job_id)

    def _checked_path(self, path: Path) -> Path:
        # Reject symlinks across jobs even when both targets are inside storage.
        if self.storage._resolve_under_root(str(path)) != path:
            raise FileNotFoundError("file not found")
        return path

    def _input_image(self, job: dict) -> tuple[Path, bytes]:
        payload = job["payload"]
        relative = Path(payload.get("image_path") or "").as_posix()
        if not re.fullmatch(r"jobs/[a-f0-9]{32}/inputs/q2q/\d{3}_[a-f0-9]{32}_[\w .-]+", relative):
            raise FileNotFoundError("image not found")
        path = self._checked_path(self.storage.root / relative)
        data = self.storage.read_bytes(str(path))
        if hashlib.sha256(data).hexdigest() != payload.get("image_sha256"):
            raise FileNotFoundError("image not found")
        return path, data

    def read_image(self, job: dict) -> bytes:
        return self._input_image(job)[1]

    def read_figure(self, job: dict, index: int) -> tuple[bytes, str]:
        from PIL import Image

        payload = job["payload"]
        ids = payload.get("figure_ids", [])
        if not job.get("project_id") or not 0 <= index < len(ids):
            raise FileNotFoundError("figure not found")
        path = self.repo.figure_path(job["project_id"], payload["source"]["number"], ids[index])
        if not path:
            raise FileNotFoundError("figure not found")
        try:
            data = self.storage.read_bytes(path)
            with Image.open(io.BytesIO(data), formats=["PNG", "JPEG", "WEBP"]) as image:
                if image.width * image.height > 20_000_000 or getattr(image, "is_animated", False):
                    raise FileNotFoundError("invalid figure")
                mime = Image.MIME[image.format]
                image.verify()
            return data, mime
        except (Image.DecompressionBombError, OSError, SyntaxError, ValueError) as exc:
            raise FileNotFoundError("figure unavailable") from exc

    def _figure_urls(self, job: dict):
        # The engine only consumes this iterator when the text is insufficient.
        # Never silently renumber a partial set of diagrams.
        size = 0
        for index in range(len(job["payload"]["figure_ids"])):
            data, mime = self.read_figure(job, index)
            size += len(data)
            if size > 20 * 1024 * 1024:
                raise ValueError("project illustrations too large")
            yield f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"

    def _output(self, job: dict) -> Path:
        if not re.fullmatch("[a-f0-9]{32}", job["job_id"]) or int(job["execution_no"]) < 1:
            raise FileNotFoundError("result not found")
        return self._checked_path(self.storage.root / "question_variants" / job["job_id"]
                                  / f"run_{int(job['execution_no'])}")

    @staticmethod
    def _verified(result: dict, attempts: int) -> bool:
        report = result.get("verification")
        return bool(result.get("question") and result.get("reference_solution")
                    and result.get("candidate_attempt") == attempts and attempts > 0
                    and isinstance(report, dict) and report.get("status") == "passed")

    def read_result(self, job: dict) -> dict | None:
        if job["status"] not in {"succeeded", "failed"}:
            return None
        try:
            path = self._checked_path(self._output(job) / "result.json")
            result = json.loads(self.storage.read_bytes(str(path)))
        except (OSError, ValueError):
            return None
        if not isinstance(result, dict) or result.get("status") != job["outcome"]:
            return None
        if job["outcome"] == "passed" and not self._verified(result, job["attempts"]):
            return None
        return result

    def read_markdown(self, job: dict) -> bytes:
        if job["status"] != "succeeded" or job["outcome"] != "passed":
            raise FileNotFoundError("result not found")
        path = self._checked_path(self._output(job) / "result.md")
        return self.storage.read_bytes(str(path))

    def recover_stale_running_jobs(self) -> int:
        return self.repo.recover_stale_running_jobs()

    def process_next_queued_job(self) -> bool:
        job = self.repo.claim_next_queued_job()
        if job is None:
            return False
        job_id, execution = job["job_id"], job["execution_no"]
        stage, attempts = "prepare", 0

        def progress(current: str, count: int) -> None:
            nonlocal stage, attempts
            stage, attempts = current, count
            if not self.repo.progress(job_id, execution, stage, attempts):
                raise ProjectConflict("execution superseded")

        try:
            source = job["payload"].get("source")
            image = None if source is not None else self._input_image(job)[0]
            output = self._output(job)
            output.mkdir(parents=True, exist_ok=False)
            figures = {"figure_urls": self._figure_urls(job)} if job["payload"].get("figure_ids") else {}
            result = self.engine.run(source=source, image=image, output=output,
                                     config=job["config"], progress=progress, **figures)
            outcome, stage, attempts = result["status"], result["stage"], result["attempts"]
            issues = result["issues"]
            if outcome not in {"passed", "needs_review", "verification_failed", "error"}:
                raise ValueError("unknown outcome")
            if outcome == "passed" and not (
                self._verified(result, attempts)
                and self._checked_path(output / "result.md").is_file()
            ):
                raise ValueError("incomplete verification")
            with (output / "result.json").open("x", encoding="utf-8") as stream:
                json.dump(result, stream, ensure_ascii=False)
        except Exception as exc:
            logger.warning("Variant job %s failed at %s (%s)", job_id, stage, type(exc).__name__)
            outcome, issues = "error", ["单题改编失败，请检查输入和服务配置后重试。"]
        self.repo.finish(job_id, execution, outcome=outcome, stage=stage, attempts=attempts, issues=issues)
        return True
