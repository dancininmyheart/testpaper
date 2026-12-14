"""Prepare immutable inputs before publishing a variant job to the worker."""
from __future__ import annotations

import hashlib
import io
from pathlib import Path
from uuid import uuid4

from backend.application.question_variant_source import TYPES, clean_question, project_sources, revise_source
from backend.domain.errors import ProjectConflict


class InvalidVariantInput(ValueError):
    pass


def _require_reviewed(repo, project_id):
    project = repo.get_project(project_id)
    if not project or project["status"] not in {"review_answers", "ready", "completed", "paper_ready"}:
        raise ProjectConflict("请先确认项目试题，或等待当前处理完成")


def _snapshot(repo, project_id, question_id):
    return project_sources(repo.get_questions(project_id), repo.get_question_images(project_id)).get(question_id)


def submit_project_question(service, repo, *, project_id, actor_user_id, request_id, body):
    question_id = body.get("question_id")
    if not isinstance(question_id, str) or not question_id.strip():
        raise InvalidVariantInput("请选择项目中的一道试题")
    _require_reviewed(repo, project_id)
    entry = _snapshot(repo, project_id, question_id)
    if entry is None:
        raise InvalidVariantInput("未找到该项目中的试题")
    source, digest, file_ids = entry
    if body.get("expected_source_hash", digest) != digest:
        raise ProjectConflict("题面已经变化，请刷新后重新确认")
    kind = body.get("question_type")
    if kind is not None:
        if not isinstance(kind, str) or kind not in TYPES:
            raise InvalidVariantInput("请选择有效题型")
        if source["question"]:
            source["question"]["type"] = kind

    def validate():
        _require_reviewed(repo, project_id)
        current = _snapshot(repo, project_id, question_id)
        if not current or current.digest != digest:
            raise ProjectConflict("题面已经变化，请刷新后重新确认")

    payload = {"source": source}
    if file_ids:
        payload["figure_ids"] = list(file_ids)
    return service.submit(actor_user_id=actor_user_id, request_id=request_id,
                          project_id=project_id, question_id=question_id,
                          payload=payload, validate=validate)


def _image_type(data: bytes) -> str:
    from PIL import Image
    try:
        with Image.open(io.BytesIO(data), formats=["PNG", "JPEG"]) as image:
            if image.width * image.height > 20_000_000 or getattr(image, "is_animated", False):
                raise InvalidVariantInput("请上传不超过 2000 万像素的静态图片")
            image.load()
            return "png" if image.format == "PNG" else "jpeg"
    except (Image.DecompressionBombError, OSError, SyntaxError) as exc:
        raise InvalidVariantInput("请上传可正常读取的 PNG 或 JPEG 图片") from exc


def submit_image(service, storage, *, actor_user_id, request_id, data):
    kind = _image_type(data)
    saved = storage.save_job_file(job_id=uuid4().hex, category="q2q", index=0,
                                  original_name=f"source.{kind}", content=data, content_type=f"image/{kind}")
    path = Path(saved.local_path).relative_to(storage.root).as_posix()
    try:
        job = service.submit(actor_user_id=actor_user_id, request_id=request_id, payload={
            "image_path": path, "image_sha256": hashlib.sha256(data).hexdigest(),
        })
    except Exception:
        storage.delete_files([saved.local_path])
        raise
    if job["payload"]["image_path"] != path:
        storage.delete_files([saved.local_path])  # Replay returned the already published input.
    return job


def can_revise(result):
    source = (result or {}).get("source")
    return bool(source and source.get("question_count") == 1 and source.get("question"))


def retry_variant(service, repo, job, *, actor_user_id, request_id, body):
    if job["status"] not in ("succeeded", "failed"):
        raise ProjectConflict("当前任务不能重新提交")
    payload = dict(job["payload"])
    # Older project jobs stored only a blanket "unreadable" flag. Rebuild
    # their attachment references only if the original question still matches.
    old = payload.get("source") or {}
    if job["project_id"] and old.get("requires_unreadable_figure") and not old.get("figure_refs"):
        current = _snapshot(repo, job["project_id"], job["question_id"])
        original = clean_question(old.get("question"))
        payload["source"] = dict(old, question=original, figure_refs=["题面含图形线索"])
        if current and original and current.source["question"]:
            if dict(current.source["question"], type=original["type"]) == original:
                payload["figure_ids"] = list(current.file_ids)
    if "question" in body:
        result = service.read_result(job)
        if not can_revise(result):
            raise InvalidVariantInput("请重新上传单题图片")
        try:
            payload["source"] = revise_source(result["source"], body["question"])
        except ValueError as exc:
            raise InvalidVariantInput(str(exc)) from exc

    def validate():
        if job["project_id"]:
            _require_reviewed(repo, job["project_id"])

    return service.submit(actor_user_id=actor_user_id, request_id=request_id, payload=payload,
                          project_id=job["project_id"], question_id=job["question_id"],
                          parent_job_id=job["job_id"], validate=validate)
