"""考试级观测构建函数，供群体画像和个人时序复用。

提取 learning_aggregation.py 中的纯函数逻辑，确保：
1. 群体聚合和个人累计使用相同的考试级观测
2. 统计口径一致（父子题去重、skill_weights、混合量尺策略）
3. 明确零分 vs 缺失评分的区别
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from typing import Any

from backend.domain.learning_evidence import graded_score, canonical_payload_hash
from backend.domain.portraits import SkillObservation, validate_skill_weights


def extract_evidence_rows(result: dict) -> list[dict]:
    """展开小题、去除父题聚合、去重评分点。

    复用 learning_aggregation.evidence_rows 的逻辑。
    """
    raw = result.get("answer_trace_display") or result.get("answer_trace") or []
    rows = []

    for row in raw if isinstance(raw, list) else []:
        if not isinstance(row, dict):
            continue

        # 展开小题
        children = row.get("sub_questions") or row.get("subquestions")
        if isinstance(children, list) and children:
            for child in children:
                if isinstance(child, dict):
                    # 继承父题的知识点标签
                    inherited = {
                        k: row[k]
                        for k in ("skill_tags", "knowledge_points", "knowledge_tags", "skills", "skill_id")
                        if k in row
                    }
                    rows.append({
                        **inherited,
                        **child,
                        "question_id": row.get("question_id"),
                        "sub_question_id": child.get("sub_question_id") or child.get("question_id")
                    })
        else:
            rows.append(row)

    # 去除父题（有小题时不重复计父题）
    parents = {str(r.get("question_id") or "") for r in rows if r.get("sub_question_id")}

    # 按 (question_id, sub_question_id) 分组
    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for row in rows:
        key = str(row.get("question_id") or ""), str(row.get("sub_question_id") or "")
        if key[0] in parents and not key[1]:
            continue  # 跳过父题
        groups[key].append(row)

    # 检测冲突重复（同一评分点有多个不同评分）
    output = []
    for key, group in sorted(groups.items()):
        signatures = {
            canonical_payload_hash({
                k: row.get(k)
                for k in ("score", "max_score", "is_correct", "correct", "grading_status", "review_required",
                          "skill_tags", "knowledge_points", "knowledge_tags", "skills", "skill_id", "skill_weights")
            })
            for row in group
        }
        output.append({**group[0], "_conflicting_duplicate": len(signatures) > 1})

    return output


def extract_row_skills(row: dict) -> list[str]:
    """从评分点提取知识点 ID 列表。"""
    skills = []

    for key in ("skill_tags", "knowledge_points", "knowledge_tags", "skills"):
        value = row.get(key)
        for item in value if isinstance(value, list) else [value]:
            if isinstance(item, dict):
                item = item.get("skill_id") or item.get("id")
            if isinstance(item, str) and item.strip():
                skills.append(item.strip())

    if not skills:
        value = row.get("skill_id") or row.get("knowledge_point")
        if value:
            skills.append(str(value))

    return sorted(set(skills))


def compute_skill_weights(row: dict, skills: list[str]) -> dict[str, float]:
    """计算知识点权重分配。

    优先使用 skill_weights（如果有效），否则等分。
    """
    explicit_weights = row.get("skill_weights")

    # 尝试使用显式权重
    if isinstance(explicit_weights, dict):
        weights = {}
        for skill in skills:
            value = explicit_weights.get(skill)
            if value is not None:
                try:
                    w = float(value)
                    if 0 <= w <= 1:
                        weights[skill] = w
                except (TypeError, ValueError):
                    pass

        # 验证权重有效性
        if len(weights) == len(skills) and validate_skill_weights(weights, skills):
            return weights

    # 回退到等分
    equal_weight = 1.0 / len(skills)
    return {skill: equal_weight for skill in skills}


def build_exam_skill_observations(
    evidence_rows: list[dict],
    *,
    skill_name_resolver: Callable[[str], str] | None = None
) -> tuple[list[SkillObservation], list[dict], str]:
    """从证据行构建考试级知识点观测。

    Returns:
        observations: 有效的知识点观测列表
        excluded: 被排除的行及原因
        scale_policy: 量尺策略（"rubric" | "binary" | "equal_fraction_mixed_rubrics"）
    """
    excluded = []
    skill_samples: dict[str, list[dict]] = defaultdict(list)

    for row in evidence_rows:
        identity = {
            "question_id": str(row.get("question_id") or ""),
            "sub_question_id": str(row.get("sub_question_id") or "")
        }

        # 检查评分状态
        try:
            score = graded_score(row)
            reason = "not_graded" if score is None else ""
        except ValueError:
            score, reason = None, "invalid_score"

        if row.get("_conflicting_duplicate"):
            score, reason = None, "conflicting_duplicate"

        if not identity["question_id"]:
            score, reason = None, "missing_question_id"

        skills = extract_row_skills(row)

        # 排除无效观测
        if score is None or not skills:
            excluded.append({**identity, "reason": reason or "missing_skill"})
            continue

        # 计算权重
        weights = compute_skill_weights(row, skills)
        validated_weights = validate_skill_weights(weights, skills)

        # 记录样本
        for skill in skills:
            if weights[skill] > 0:
                skill_samples[skill].append({
                    "score": score[0],
                    "max": score[1],
                    "weight": weights[skill],
                    "coarse": len(skills) > 1 and not validated_weights,
                    "binary": row.get("score") is None  # 是否为二元评分
                })

    # 检测混合量尺
    all_samples = [s for samples in skill_samples.values() for s in samples]
    has_binary = any(s["binary"] for s in all_samples)
    has_rubric = any(not s["binary"] for s in all_samples)
    mixed_scale = has_binary and has_rubric

    scale_policy = "equal_fraction_mixed_rubrics" if mixed_scale else "binary" if has_binary else "rubric"

    # 构建观测
    observations = []
    for skill_id, samples in skill_samples.items():
        # Binary-only 项目没有 rubric scale，使用比例；混合时统一为比例
        use_ratio = mixed_scale or all(s["binary"] for s in samples)

        numerator = sum(
            s["weight"] * (s["score"] / s["max"] if use_ratio else s["score"])
            for s in samples
        )
        denominator = sum(
            s["weight"] * (1 if use_ratio else s["max"])
            for s in samples
        )

        skill_name = skill_name_resolver(skill_id) if skill_name_resolver else skill_id

        observations.append(SkillObservation(
            skill_id=skill_id,
            skill_name=skill_name,
            value=numerator / denominator,
            question_count=len(samples),
            coarse_attribution=any(s["coarse"] for s in samples),
            scale_policy=scale_policy
        ))

    return observations, excluded, scale_policy


def aggregate_group_skill_metrics(
    student_observations: dict[int, list[SkillObservation]]
) -> dict[str, dict[str, Any]]:
    """学生等权群体聚合。

    Args:
        student_observations: {student_pk: [SkillObservation]}

    Returns:
        {skill_id: {
            "skill_id": str,
            "skill_name": str,
            "mean_value": float | None,  # 空集返回 None，不是 0
            "student_count": int,
            "low_performance_count": int,  # < 0.6
            "high_performance_count": int,  # >= 0.8
            "question_count_total": int,
            "scale_policy": str
        }}
    """
    skill_aggregates: dict[str, dict] = {}

    # 按知识点收集所有学生的观测
    skill_student_values: dict[str, list[tuple[int, float]]] = defaultdict(list)
    skill_metadata: dict[str, dict] = {}

    for student_pk, observations in student_observations.items():
        for obs in observations:
            skill_student_values[obs.skill_id].append((student_pk, obs.value))

            # 记录元数据（取第一个学生的，后续应统一）
            if obs.skill_id not in skill_metadata:
                skill_metadata[obs.skill_id] = {
                    "skill_name": obs.skill_name,
                    "scale_policy": obs.scale_policy,
                    "question_count_total": 0
                }
            skill_metadata[obs.skill_id]["question_count_total"] += obs.question_count

    # 计算群体指标（学生等权）
    for skill_id, student_values in skill_student_values.items():
        values = [v for _, v in student_values]
        student_count = len(values)

        meta = skill_metadata[skill_id]

        skill_aggregates[skill_id] = {
            "skill_id": skill_id,
            "skill_name": meta["skill_name"],
            "mean_value": sum(values) / student_count if student_count > 0 else None,
            "student_count": student_count,
            "low_performance_count": sum(1 for v in values if v < 0.6),
            "high_performance_count": sum(1 for v in values if v >= 0.8),
            "question_count_total": meta["question_count_total"],
            "scale_policy": meta["scale_policy"]
        }

    return skill_aggregates
