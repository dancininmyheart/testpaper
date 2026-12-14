from __future__ import annotations

import json
import re

from flask import Blueprint, Response, request, url_for

from backend.api.deps import (
    ApiError, _get_ctx, _json_response, _parse_json_body, _read_uploads,
    _require_project_access, _require_user,
)
from backend.application.question_variant_commands import (
    InvalidVariantInput, can_revise, retry_variant, submit_image, submit_project_question,
)
from backend.application.question_variant_service import VariantConfigError

bp = Blueprint("question_variants", __name__, url_prefix="/api/v1")
_FIELDS = ("job_id", "project_id", "question_id", "parent_job_id", "source_kind",
           "status", "stage", "attempts", "outcome", "issues", "created_at", "finished_at")


@bp.errorhandler(InvalidVariantInput)
def _invalid(exc):
    return _json_response({"ok": False, "error": {"code": "INVALID_INPUT", "message": str(exc)}}, 400)


@bp.errorhandler(VariantConfigError)
def _unconfigured(exc):
    return _json_response({"ok": False, "error": {
        "code": "Q2Q_CONFIG", "message": "单题改编配置不可用，请检查模型配置和课程库",
    }}, 503)


@bp.errorhandler(FileNotFoundError)
def _missing_artifact(exc):
    return _json_response({"ok": False, "error": {
        "code": "NOT_FOUND", "message": "未找到任务文件",
    }}, 404)


def _request_id(body):
    if not _get_ctx().settings.q2q_enabled:
        raise ApiError(503, "暂未开放单题改编", "Q2Q_DISABLED")
    key = body.get("request_id")
    if not isinstance(key, str) or not re.fullmatch(r"[a-zA-Z0-9_.:-]{1,128}", key):
        raise ApiError(400, "请提供有效的 request_id")
    return key


def _authorized_job(user, job_id):
    job = _get_ctx().question_variant_service.repo.get_job(job_id)
    if not job:
        raise ApiError(404, "未找到改编记录", "NOT_FOUND")
    if job["project_id"] is not None:
        _require_project_access(user, job["project_id"])
    elif user.role != "admin" and job["created_by"] != user.id:
        raise ApiError(403, "无权访问该记录", "FORBIDDEN")
    return job


def _summary(job):
    public = {key: job[key] for key in _FIELDS}
    public["can_retry"] = _get_ctx().settings.q2q_enabled and job["status"] in ("succeeded", "failed")
    public["can_export"] = job["status"] == "succeeded" and job["outcome"] == "passed"
    return public


@bp.post("/paper-projects/<project_id>/question-variants")
def from_project(project_id):
    user, _ = _require_user("teacher", "admin")
    _require_project_access(user, project_id)
    ctx = _get_ctx()
    body = _parse_json_body()
    job = submit_project_question(ctx.question_variant_service, ctx.paper_repo,
                                  project_id=project_id, actor_user_id=user.id,
                                  request_id=_request_id(body), body=body)
    return _json_response(_summary(job), 202)


@bp.post("/question-variants")
def from_image():
    user, _ = _require_user("teacher", "admin")
    ctx = _get_ctx()
    key = _request_id(request.form)
    if len(request.files.getlist("image")) != 1 or len(request.files) != 1:
        raise ApiError(400, "请上传一张单题图片")
    _, data, _ = _read_uploads("image")[0]
    job = submit_image(ctx.question_variant_service, ctx.storage, actor_user_id=user.id,
                       request_id=key, data=data)
    return _json_response(_summary(job), 202)


@bp.get("/question-variants")
def history():
    user, _ = _require_user("teacher", "admin")
    project_id = request.args.get("project_id")
    if project_id is not None:
        _require_project_access(user, project_id)
    try:
        limit = int(request.args.get("limit", "30"))
        offset = int(request.args.get("offset", "0"))
    except ValueError:
        raise ApiError(400, "分页参数必须为整数") from None
    if not 1 <= limit <= 100 or not 0 <= offset <= 2**31 - 1:
        raise ApiError(400, "分页参数超出范围")
    jobs = _get_ctx().question_variant_service.repo.list_jobs(
        actor_user_id=user.id, is_admin=user.role == "admin", project_id=project_id,
        question_id=request.args.get("question_id"), limit=limit, offset=offset,
    )
    return _json_response({"items": [_summary(job) for job in jobs]})


@bp.get("/question-variants/<job_id>")
def detail(job_id):
    user, _ = _require_user("teacher", "admin")
    job = _authorized_job(user, job_id)
    data = _summary(job)
    result = _get_ctx().question_variant_service.read_result(job)
    data["result"] = result
    if job["status"] == "succeeded" and result is None:
        data["can_export"] = False
        data["issues"] = ["结果文件缺失或验题记录不完整，请重新生成"]
    data["can_revise"] = data["can_retry"] and can_revise(result)
    if job["source_kind"] == "image":
        data["image_url"] = url_for(".image", job_id=job_id)
    elif job["payload"].get("figure_ids"):
        data["project_figure_urls"] = [
            url_for(".figure", job_id=job_id, index=index)
            for index in range(len(job["payload"]["figure_ids"]))
        ]
    return _json_response(data)


@bp.get("/question-variants/<job_id>/figures/<int:index>")
def figure(job_id, index):
    user, _ = _require_user("teacher", "admin")
    job = _authorized_job(user, job_id)
    data, mime = _get_ctx().question_variant_service.read_figure(job, index)
    return Response(data, mimetype=mime, headers={
        "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store",
    })


@bp.post("/question-variants/<job_id>/retry")
def retry(job_id):
    user, _ = _require_user("teacher", "admin")
    job = _authorized_job(user, job_id)
    ctx = _get_ctx()
    body = _parse_json_body()
    child = retry_variant(ctx.question_variant_service, ctx.paper_repo, job,
                          actor_user_id=user.id, request_id=_request_id(body), body=body)
    return _json_response(_summary(child), 202)


@bp.get("/question-variants/<job_id>/image")
def image(job_id):
    user, _ = _require_user("teacher", "admin")
    job = _authorized_job(user, job_id)
    if job["source_kind"] != "image":
        raise ApiError(404, "该任务没有上传图片", "NOT_FOUND")
    content = _get_ctx().question_variant_service.read_image(job)
    return Response(content, mimetype="image/png" if content.startswith(b"\x89PNG") else "image/jpeg",
                    headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})


@bp.get("/question-variants/<job_id>/export")
def export(job_id):
    user, _ = _require_user("teacher", "admin")
    job = _authorized_job(user, job_id)
    fmt = request.args.get("format", "md")
    if fmt not in ("md", "json"):
        raise ApiError(400, "仅支持 Markdown 和 JSON")
    service = _get_ctx().question_variant_service
    if not _summary(job)["can_export"]:
        raise ApiError(409, "验题通过后才可导出", "NOT_VERIFIED")
    result = service.read_result(job)
    if not result:
        raise ApiError(409, "当前候选的验题记录不完整", "NOT_VERIFIED")
    if fmt == "md":
        content = service.read_markdown(job)
        mime = "text/markdown"
    else:
        content = json.dumps(result, ensure_ascii=False, indent=2).encode()
        mime = "application/json"
    return Response(content, mimetype=mime, headers={
        "Content-Disposition": f'attachment; filename="q2q-{job_id}.{fmt}"',
        "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
    })
