"""群体学习画像 API 路由。"""
from __future__ import annotations

from typing import Any

from flask import Blueprint, request

from backend.api.deps import ApiError, _get_ctx, _json_response, _require_user

# Blueprint 定义
bp = Blueprint("group_portraits", __name__)


@bp.get("/api/projects/<project_id>/portrait")
def get_project_portrait(project_id: str) -> tuple[dict[str, Any], int]:
    """获取项目的群体学习画像。

    Query Params:
        subject_key (optional): 学科筛选

    Returns:
        GroupPortraitResponse: 群体画像数据
    """
    ctx = _get_ctx()
    user, _token = _require_user()

    if not ctx.group_portrait_service:
        raise ApiError(503, "群体画像服务不可用", "SERVICE_UNAVAILABLE")

    # 获取可选的学科筛选参数
    subject_key = request.args.get("subject_key")

    try:
        # 调用服务层
        portrait = ctx.group_portrait_service.build_project_exam_portrait(
            project_id=project_id,
            owner_user_id=user.id,
            subject_filter=subject_key
        )

        # 转换为响应格式
        response = {
            "project_id": portrait["project_id"],
            "owner_user_id": portrait["owner_user_id"],
            "subject_key": portrait.get("subject_key"),
            "coverage": {
                "submitted_student_count": portrait["coverage"]["submitted_student_count"],
                "reviewed_student_count": portrait["coverage"]["reviewed_student_count"],
                "legacy_unfrozen_count": portrait["coverage"]["legacy_unfrozen_count"],
                "review_coverage_ratio": portrait["coverage"]["review_coverage_ratio"],
            },
            "exam_overview": {
                "status": portrait["exam_overview"]["status"],
                "mean_overall_mastery": portrait["exam_overview"].get("mean_overall_mastery"),
                "std_overall_mastery": portrait["exam_overview"].get("std_overall_mastery"),
            },
            "skill_metrics": [
                {
                    "skill_id": skill["skill_id"],
                    "skill_name": skill["skill_name"],
                    "mean_value": skill["mean_value"],
                    "std_value": skill["std_value"],
                    "student_count": skill["student_count"],
                    "total_question_count": skill["total_question_count"],
                    "risk_level": skill["risk_level"],
                    "evidence_strength": skill["evidence_strength"],
                }
                for skill in portrait["skill_metrics"]
            ],
            "metadata": {
                "schema_version": portrait["metadata"]["schema_version"],
                "algorithm_version": portrait["metadata"]["algorithm_version"],
                "generated_at": portrait["metadata"]["generated_at"],
                "source_hash": portrait["metadata"]["source_hash"],
                "revision_cutoff": portrait["metadata"]["revision_cutoff"],
            },
            "version_token": portrait["version_token"],
        }

        return _json_response(response)

    except ValueError as e:
        # 业务逻辑错误（如项目不存在、无权限等）
        raise ApiError(400, str(e), "INVALID_REQUEST")
    except Exception as e:
        # 未预期的错误
        import traceback
        print(f"Error building group portrait: {traceback.format_exc()}")
        raise ApiError(500, f"生成群体画像失败: {str(e)}", "INTERNAL_ERROR")
