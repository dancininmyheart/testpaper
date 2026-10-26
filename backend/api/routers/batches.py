from __future__ import annotations

import json

from flask import Blueprint, Response, request

from backend.api.deps import (
    ApiError,
    _get_ctx,
    _json_response,
    _normalize_mode,
    _require_batch_access,
    _require_user,
)
from backend.application.zip_parser import BatchParseError

bp = Blueprint("batches", __name__)

# zip 文件大小上限：100 MB（解析器内部还有解压后总量校验）
_MAX_ZIP_BYTES = 100 * 1024 * 1024


def _read_zip_upload() -> bytes:
    """读取 multipart 里的 batch_file 字段并做基础校验。"""
    storage = request.files.get("batch_file")
    if storage is None:
        raise ApiError(status_code=400, message="batch_file is required")
    content = storage.read()
    if not content:
        raise ApiError(status_code=400, message="batch_file is empty")
    if len(content) > _MAX_ZIP_BYTES:
        raise ApiError(
            status_code=413,
            message=f"zip 太大（{len(content)} 字节），上限 {_MAX_ZIP_BYTES // (1024 * 1024)} MB",
        )
    return content


def _read_student_id_map() -> dict[str, str] | None:
    """读取可选的 student_id_map 表单字段（JSON 字符串）。

    前端可上传 {"目录名": "正式学号"} 来覆盖 zip 内文件夹名作为学号。
    """
    raw = request.form.get("student_id_map")
    if not raw or not raw.strip():
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ApiError(status_code=400, message="student_id_map 必须是合法 JSON 对象") from exc
    if not isinstance(data, dict):
        raise ApiError(status_code=400, message="student_id_map 必须是 JSON 对象")
    cleaned: dict[str, str] = {}
    for k, v in data.items():
        k_str = str(k).strip()
        v_str = str(v).strip()
        if k_str and v_str:
            cleaned[k_str] = v_str
    return cleaned or None


@bp.post("/api/v1/analysis/batches")
def batches_create() -> Response:
    """上传 zip 创建批量分析任务。

    multipart/form-data 字段：
      batch_file:      zip 文件（必需）
      input_mode:      场景（可选，不传则按文件组合/manifest 自动推断）
      vision_profile:  视觉模型 profile（可选）
      text_profile:    文本模型 profile（可选）
      template_job_id: 已成功的模板 job（可选，复用其预切题/答案）
    """
    ctx = _get_ctx()
    user, _ = _require_user("teacher", "admin")
    if ctx.batch_service is None:
        raise ApiError(status_code=500, message="batch service not ready")
    zip_bytes = _read_zip_upload()

    input_mode = _normalize_mode(request.form.get("input_mode") or "", field="input_mode")
    vision_profile = (request.form.get("vision_profile") or "").strip() or None
    text_profile = (request.form.get("text_profile") or "").strip() or None
    template_job_id = (request.form.get("template_job_id") or "").strip() or None
    student_id_map = _read_student_id_map()

    try:
        result = ctx.batch_service.create_batch(
            zip_bytes=zip_bytes,
            created_by=user.id,
            input_mode=input_mode,
            vision_profile=vision_profile,
            text_profile=text_profile,
            template_job_id=template_job_id,
            student_id_map=student_id_map,
        )
    except BatchParseError as exc:
        raise ApiError(status_code=400, message=str(exc)) from exc
    except ValueError as exc:
        raise ApiError(status_code=400, message=str(exc)) from exc

    ctx.audit_service.log(
        actor_user_id=user.id,
        action="batch_created",
        target_type="analysis_batch",
        target_id=result.batch_id,
        detail={
            "job_count": result.total,
            "effective_mode": result.effective_mode,
            "template_job_id": template_job_id or "",
            "has_student_id_map": student_id_map is not None,
        },
    )
    progress = ctx.batch_service.get_progress(result.batch_id)
    return _json_response(progress, status_code=201)


@bp.get("/api/v1/analysis/batches/<batch_id>")
def batches_get(batch_id: str) -> Response:
    ctx = _get_ctx()
    user, _ = _require_user("teacher", "admin")
    _require_batch_access(user, batch_id)
    if ctx.batch_service is None:
        raise ApiError(status_code=500, message="batch service not ready")
    try:
        progress = ctx.batch_service.get_progress(batch_id)
    except KeyError as exc:
        raise ApiError(status_code=404, message=str(exc)) from exc
    return _json_response(progress)


@bp.get("/api/v1/analysis/batches")
def batches_list() -> Response:
    ctx = _get_ctx()
    user, _ = _require_user("teacher", "admin")
    if ctx.batch_repo is None:
        raise ApiError(status_code=500, message="batch repo not ready")
    limit_raw = request.args.get("limit", "20")
    try:
        safe_limit = max(1, min(200, int(limit_raw)))
    except ValueError as exc:
        raise ApiError(status_code=400, message="limit must be integer") from exc
    created_by = None if user.role == "admin" else user.id
    batch_ids = ctx.batch_repo.list_batch_ids(created_by=created_by, limit=safe_limit)
    items = [ctx.batch_repo.get_batch(bid) for bid in batch_ids]
    return _json_response({"items": [i for i in items if i]})


@bp.post("/api/v1/analysis/batches/<batch_id>/retry-failed")
def batches_retry_failed(batch_id: str) -> Response:
    ctx = _get_ctx()
    user, _ = _require_user("teacher", "admin")
    _require_batch_access(user, batch_id)
    if ctx.batch_service is None:
        raise ApiError(status_code=500, message="batch service not ready")
    try:
        info = ctx.batch_service.retry_failed(batch_id=batch_id, actor_user_id=user.id)
    except KeyError as exc:
        raise ApiError(status_code=404, message=str(exc)) from exc
    except ValueError as exc:
        raise ApiError(status_code=400, message=str(exc)) from exc
    ctx.audit_service.log(
        actor_user_id=user.id,
        action="batch_retry_failed",
        target_type="analysis_batch",
        target_id=batch_id,
        detail={"retried": info["retried"]},
    )
    return _json_response(info)


@bp.post("/api/v1/analysis/batches/<batch_id>/cancel")
def batches_cancel(batch_id: str) -> Response:
    ctx = _get_ctx()
    user, _ = _require_user("teacher", "admin")
    _require_batch_access(user, batch_id)
    if ctx.batch_service is None:
        raise ApiError(status_code=500, message="batch service not ready")
    try:
        info = ctx.batch_service.cancel_pending(batch_id=batch_id)
    except KeyError as exc:
        raise ApiError(status_code=404, message=str(exc)) from exc
    ctx.audit_service.log(
        actor_user_id=user.id,
        action="batch_cancel_pending",
        target_type="analysis_batch",
        target_id=batch_id,
        detail={"canceled": info["canceled"]},
    )
    return _json_response(info)


@bp.get("/api/v1/analysis/batches/<batch_id>/summary.json")
def batches_download_summary(batch_id: str) -> Response:
    """下载批次汇总 JSON：整体统计 + 每位学生得分 + 每题正确率。"""
    ctx = _get_ctx()
    user, _ = _require_user("teacher", "admin")
    _require_batch_access(user, batch_id)
    if ctx.batch_service is None:
        raise ApiError(status_code=500, message="batch service not ready")
    try:
        filename, body = ctx.batch_service.build_summary_download(batch_id)
    except KeyError as exc:
        raise ApiError(status_code=404, message=str(exc)) from exc
    return Response(
        response=body,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        mimetype="application/json; charset=utf-8",
    )


@bp.get("/api/v1/analysis/batches/<batch_id>/reports.zip")
def batches_download_reports_zip(batch_id: str) -> Response:
    """下载批次报告压缩包：每学生 JSON (+PDF) + 顶层 summary.json。

    query 参数:
      include_pdf: "0" / "false" 可跳过 PDF，只导 JSON，节省体积（默认 true）。
    """
    ctx = _get_ctx()
    user, _ = _require_user("teacher", "admin")
    _require_batch_access(user, batch_id)
    if ctx.batch_service is None:
        raise ApiError(status_code=500, message="batch service not ready")
    include_pdf = (request.args.get("include_pdf") or "1").strip().lower() not in ("0", "false", "no")
    try:
        filename, body = ctx.batch_service.build_reports_zip(batch_id, include_pdf=include_pdf)
    except KeyError as exc:
        raise ApiError(status_code=404, message=str(exc)) from exc
    return Response(
        response=body,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        mimetype="application/zip",
    )
