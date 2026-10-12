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
        portrait = ctx.group_portrait_service.get_project_portrait(
            project_id=project_id,
            owner_user_id=user.id,
            subject_key=subject_key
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
                    "student_count": skill["student_count"],
                    "total_question_count": skill.get("question_count_total", 0),
                    "risk_level": skill["risk_level"],
                    "evidence_strength": skill.get("evidence_strength", "unknown"),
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


@bp.get("/api/projects/<project_id>/students")
def get_project_students(project_id: str) -> tuple[dict[str, Any], int]:
    """获取项目中所有学生的审核记录列表。

    返回每个学生的最新审核记录，包含 revision_id 用于跳转到证据详情页面。

    Args:
        project_id: 项目 ID

    Returns:
        students: 学生审核记录列表
    """
    ctx = _get_ctx()
    user, _token = _require_user()

    if not ctx.evidence_port:
        raise ApiError(503, "证据服务不可用", "SERVICE_UNAVAILABLE")

    try:
        # 批量获取项目中所有学生的审核证据
        evidences = ctx.evidence_port.get_project_approved_evidence(
            project_id=project_id,
            owner_user_id=user.id,
            subject_key=None
        )

        # 转换为学生列表格式（evidences 是 dict[student_pk, evidence_data]）
        students = []
        for student_pk, evidence in evidences.items():
            # 解析 evidence_json 获取总分信息
            total_score = 0.0
            max_score = 0.0
            evidence_json = evidence.get("evidence_json")
            if evidence_json:
                # 使用 evidence_rows() 处理 answer_trace/answer_trace_display
                from backend.application.learning_aggregation import evidence_rows
                from backend.domain.learning_evidence import graded_score

                rows = evidence_rows(evidence_json)
                for row in rows:
                    score_tuple = graded_score(row)
                    if score_tuple:
                        s, m, _ = score_tuple
                        total_score += s
                        max_score += m

            score_rate = (total_score / max_score * 100) if max_score > 0 else 0

            students.append({
                "revision_id": evidence["revision_id"],
                "student_pk": student_pk,
                "student_id": evidence.get("student_id"),
                "total_score": total_score,
                "max_score": max_score,
                "score_rate": round(score_rate, 1),
                "reviewed_at": evidence.get("reviewed_at"),
                "context_hash": evidence.get("context_hash"),
            })

        # 按 student_id 排序
        students.sort(key=lambda s: s.get("student_id") or "")

        return _json_response({
            "project_id": project_id,
            "students": students,
            "total_count": len(students),
        })

    except ApiError:
        raise
    except ValueError as e:
        raise ApiError(400, str(e), "INVALID_REQUEST")
    except Exception as e:
        import traceback
        print(f"Error fetching project students: {traceback.format_exc()}")
        raise ApiError(500, f"获取学生列表失败: {str(e)}", "INTERNAL_ERROR")


@bp.get("/api/portraits/evidence/<int:revision_id>")
def get_evidence_detail(revision_id: int) -> tuple[dict[str, Any], int]:
    """获取单条审核证据的详细信息。

    包含冻结的 learning_context 和证据行 (evidence_rows)。

    Args:
        revision_id: 审核修订版本 ID

    Returns:
        EvidenceDetailResponse: 证据详细信息

    Raises:
        401: 未认证
        403: 无权限访问（owner_user_id 不匹配）
        404: 证据不存在
    """
    ctx = _get_ctx()
    user, _token = _require_user()

    if not ctx.evidence_port:
        raise ApiError(503, "证据服务不可用", "SERVICE_UNAVAILABLE")

    try:
        # 获取证据详情
        evidence = ctx.evidence_port.get_approved_revision_by_id(
            revision_id=revision_id,
            owner_user_id=user.id
        )

        if not evidence:
            raise ApiError(404, "证据不存在或无权限访问", "NOT_FOUND")

        # 解析 JSON 字段
        import json

        try:
            learning_context = json.loads(evidence.get("learning_context_json")) if evidence.get("learning_context_json") else None
        except (json.JSONDecodeError, TypeError):
            learning_context = None

        try:
            evidence_json = json.loads(evidence.get("evidence_json")) if evidence.get("evidence_json") else {}
        except (json.JSONDecodeError, TypeError):
            evidence_json = {}

        # 提取 evidence_rows
        evidence_rows = evidence_json.get("evidence", [])

        # 构建响应
        response = {
            "revision_id": evidence["revision_id"],
            "student_pk": evidence["student_pk"],
            "student_id": evidence.get("student_id"),
            "project_id": evidence["project_id"],
            "owner_user_id": evidence["owner_user_id"],
            "learning_context": learning_context,
            "context_hash": evidence.get("context_hash"),
            "evidence_rows": evidence_rows,
            "reviewed_at": evidence.get("reviewed_at"),
            "observed_at": evidence.get("observed_at"),
            "time_source": evidence.get("time_source"),
        }

        return _json_response(response)

    except ApiError:
        raise
    except ValueError as e:
        raise ApiError(400, str(e), "INVALID_REQUEST")
    except Exception as e:
        import traceback
        print(f"Error fetching evidence detail: {traceback.format_exc()}")
        raise ApiError(500, f"获取证据详情失败: {str(e)}", "INTERNAL_ERROR")
