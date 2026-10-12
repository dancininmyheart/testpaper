"""证据冻结服务 — Phase A1: 学习上下文冻结。

在审核流程中冻结 LearningContext，确保群体画像与时序建模使用一致的学习语境。
"""
from __future__ import annotations

from typing import Any
import hashlib
import json

from backend.domain.portraits import LearningContext, LearningScope, ScoringManifest


def freeze_learning_context(
    *,
    student_pk: int,
    project_id: str,
    evidence_json: dict[str, Any],
    subject_key: str | None = None,
    skill_namespace: str = "v1",
    observed_at: str,
    observed_at_precision: str = "minute"
) -> tuple[dict[str, Any], str]:
    """从证据中提取并冻结学习上下文。

    Args:
        student_pk: 学生主键
        project_id: 项目 ID
        evidence_json: 证据 JSON（包含 questions 列表）
        subject_key: 学科标识（如 "math", "physics"）
        skill_namespace: 知识点命名空间版本
        observed_at: 观测时间（ISO 8601）
        observed_at_precision: 时间精度（"minute", "hour", "day"）

    Returns:
        (learning_context_dict, context_hash) 元组
    """
    # 从 evidence 中提取 scoring manifest
    questions = evidence_json.get("questions", [])

    # 计算题目总数和满分
    question_count = len(questions)
    total_max_score = sum(q.get("max_score", 0.0) for q in questions)

    # 确定评分策略（从第一题推断）
    scale_policy = "rubric"  # 默认
    if questions:
        first_q = questions[0]
        if "rubric" in first_q:
            scale_policy = "rubric"
        elif first_q.get("max_score", 0) == 1:
            scale_policy = "binary"

    # 计算 manifest hash（包含题目 ID 和分值）
    manifest_items = [
        f"{q.get('question_id', '')}:{q.get('max_score', 0.0)}"
        for q in sorted(questions, key=lambda x: x.get("question_id", ""))
    ]
    manifest_data = "|".join(manifest_items)
    manifest_hash = hashlib.sha256(manifest_data.encode()).hexdigest()[:16]

    # 构建 ScoringManifest
    scoring_manifest = ScoringManifest(
        manifest_hash=manifest_hash,
        scale_policy=scale_policy,
        question_count=question_count,
        total_max_score=total_max_score
    )

    # 构建 LearningContext
    context = LearningContext(
        student_pk=student_pk,
        subject_key=subject_key,
        skill_namespace=skill_namespace,
        scoring_manifest=scoring_manifest,
        observed_at=observed_at,
        observed_at_precision=observed_at_precision
    )

    # 序列化并计算 hash
    context_dict = context.to_dict()
    context_hash = context.compute_hash()

    return context_dict, context_hash


def update_approved_revision_context(
    db: Any,
    *,
    revision_id: int,
    learning_context_json: dict[str, Any],
    context_hash: str
) -> None:
    """更新已审核证据的学习上下文字段。

    Args:
        db: Database 实例
        revision_id: 审核证据行 ID
        learning_context_json: LearningContext 序列化字典
        context_hash: 上下文哈希值

    Raises:
        RuntimeError: 如果更新失败（触发器阻止）
    """
    # approved_report_revisions 有 immutable trigger，只允许新增
    # 但 learning_context_json 和 context_hash 是新增的列，可以回填一次

    # 检查是否已经有值（避免重复更新）
    row = db.query_one(
        "SELECT learning_context_json FROM approved_report_revisions WHERE revision_id = ?",
        (revision_id,)
    )

    if not row:
        raise ValueError(f"Revision {revision_id} not found")

    if row["learning_context_json"] is not None:
        # 已经冻结，不允许修改
        return

    # 回填上下文字段
    db.execute(
        """
        UPDATE approved_report_revisions
        SET learning_context_json = ?, context_hash = ?
        WHERE revision_id = ?
          AND learning_context_json IS NULL
        """,
        (json.dumps(learning_context_json, ensure_ascii=False), context_hash, revision_id)
    )


def backfill_legacy_contexts(
    db: Any,
    *,
    owner_user_id: int,
    skill_namespace: str = "v1",
    batch_size: int = 100
) -> dict[str, Any]:
    """批量回填历史证据的学习上下文。

    Args:
        db: Database 实例
        owner_user_id: 用户 ID（限制回填范围）
        skill_namespace: 知识点命名空间版本
        batch_size: 批量处理大小

    Returns:
        统计信息字典
    """
    # 查找需要回填的证据
    query = """
        SELECT
            revision_id,
            student_pk,
            student_id,
            project_id,
            evidence_json,
            observed_at
        FROM approved_report_revisions
        WHERE owner_user_id = ?
          AND evidence_json IS NOT NULL
          AND learning_context_json IS NULL
        LIMIT ?
    """

    rows = db.query_all(query, (owner_user_id, batch_size))

    updated_count = 0
    skipped_count = 0
    error_count = 0

    for row in rows:
        try:
            # 解析 evidence_json
            evidence_json = json.loads(row["evidence_json"])

            # 冻结上下文
            context_dict, context_hash = freeze_learning_context(
                student_pk=row["student_pk"],
                project_id=row["project_id"],
                evidence_json=evidence_json,
                subject_key=None,  # 历史数据学科未知
                skill_namespace=skill_namespace,
                observed_at=row["observed_at"],
                observed_at_precision="minute"
            )

            # 更新数据库
            update_approved_revision_context(
                db,
                revision_id=row["revision_id"],
                learning_context_json=context_dict,
                context_hash=context_hash
            )

            updated_count += 1

        except json.JSONDecodeError:
            # 损坏的 JSON，跳过
            skipped_count += 1
            continue
        except Exception as e:
            # 其他错误，记录并跳过
            error_count += 1
            print(f"[WARN] Failed to backfill revision {row['revision_id']}: {e}")
            continue

    return {
        "updated": updated_count,
        "skipped": skipped_count,
        "errors": error_count,
        "total_processed": len(rows)
    }
