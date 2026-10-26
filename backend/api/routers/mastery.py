from __future__ import annotations

from typing import Any, Callable

from flask import Blueprint, Response, request

from backend.api.deps import ApiError, _get_ctx, _json_response, _parse_json_body, _require_user
from backend.domain.mastery_events import MasteryRevisionConflict

bp = Blueprint("mastery", __name__)


def _query_scope(user: Any) -> dict[str, Any]:
    return {"actor_user_id": user.id, "actor_role": user.role,
            "owner_user_id": request.args.get("owner_user_id"),
            "as_of": request.args.get("as_of"), "data_version": request.args.get("data_version"),
            "config_hash": request.args.get("config_hash")}


def _respond(action: Callable[..., Any], **arguments: Any) -> Response:
    try:
        return _json_response(action(**arguments))
    except PermissionError as exc:
        raise ApiError(status_code=403, message="forbidden") from exc
    except MasteryRevisionConflict as exc:
        raise ApiError(status_code=409, message=str(exc)) from exc
    except LookupError as exc:
        raise ApiError(status_code=404, message=str(exc)) from exc
    except ValueError as exc:
        raise ApiError(status_code=400, message=str(exc)) from exc


@bp.post("/api/v1/mastery/events:ingest")
def mastery_ingest() -> Response:
    user, _ = _require_user("teacher", "admin")
    return _respond(_get_ctx().mastery_service.ingest, payload=_parse_json_body(),
                    actor_user_id=user.id, actor_role=user.role)


@bp.get("/api/v1/students/<student_id>/mastery")
def mastery_get_student_mastery(student_id: str) -> Response:
    user, _ = _require_user("teacher", "admin")
    try:
        limit = max(1, min(100, int(request.args.get("recent_limit", "20"))))
    except ValueError as exc:
        raise ApiError(status_code=400, message="recent_limit must be integer") from exc
    return _respond(_get_ctx().mastery_service.get_student_mastery,
                    student_id=student_id, recent_limit=limit, **_query_scope(user))


@bp.get("/api/v1/students/<student_id>/report")
def mastery_get_student_report(student_id: str) -> Response:
    user, _ = _require_user("teacher", "admin")
    return _respond(_get_ctx().mastery_service.get_student_report,
                    student_id=student_id, range_expr=request.args.get("range", "30d"), **_query_scope(user))


@bp.get("/api/v1/exams/<paper_id>/analysis")
def mastery_get_exam_analysis(paper_id: str) -> Response:
    user, _ = _require_user("teacher", "admin")
    return _respond(_get_ctx().mastery_service.get_exam_analysis, paper_id=paper_id,
                    project_id=request.args.get("project_id"), **_query_scope(user))


@bp.get("/api/v1/exams/<paper_id>/group-summary")
def mastery_get_group_summary(paper_id: str) -> Response:
    user, _ = _require_user("teacher", "admin")
    return _respond(_get_ctx().mastery_service.get_group_exam_summary, paper_id=paper_id,
                    project_id=request.args.get("project_id"), **_query_scope(user))
