"""群体画像 API 端点。

提供项目级群体学习画像数据。
"""
from __future__ import annotations

from flask import Blueprint, request

from backend.api.deps import (
    ApiError,
    _get_ctx,
    _json_response,
    _require_project_access,
    _require_user,
)

bp = Blueprint("group_portraits", __name__)


@bp.route("/api/projects/<project_id>/portrait", methods=["GET"])
def get_project_portrait(project_id: str):
    """获取项目群体画像。

    查询参数:
    - subject_key: 可选，学科筛选（如 "math", "physics"）

    响应:
    {
        "ok": true,
        "data": {
            "project_id": "proj_123",
            "skill_observations": [
                {
                    "skill_id": "algebra",
                    "skill_name": "代数",
                    "group_mean": 0.75,
                    "group_std": 0.15,
                    "student_count": 30,
                    "observation_count": 45,
                    "scale_policy": "rubric"
                }
            ],
            "coverage": {
                "total_students": 30,
                "submitted_count": 28,
                "approved_count": 25
            },
            "metadata": {
                "observation_type": "exam",
                "generated_at": "2026-10-12T10:30:00Z"
            }
        }
    }
    """
    # 权限验证
    user, _ = _require_user("teacher", "admin")
    _require_project_access(user, project_id)

    # 获取查询参数
    subject_key = request.args.get("subject_key")
    if subject_key is not None:
        subject_key = subject_key.strip() or None

    # 调用服务
    ctx = _get_ctx()
    try:
        portrait = ctx.group_portrait_service.get_project_portrait(
            project_id=project_id,
            owner_user_id=user.id,
            subject_key=subject_key
        )
    except ValueError as exc:
        raise ApiError(status_code=400, message=str(exc), code="INVALID_REQUEST") from exc
    except LookupError as exc:
        raise ApiError(status_code=404, message=str(exc), code="NOT_FOUND") from exc

    return _json_response(portrait)


@bp.errorhandler(ApiError)
def _handle_api_error(exc: ApiError):
    return _json_response(
        {"ok": False, "error": {"code": exc.code, "message": exc.message}},
        status_code=exc.status_code
    )
