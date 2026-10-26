"""群体画像服务。

负责单次考试群体统计的业务逻辑：
1. 学生等权聚合
2. 覆盖率与质量监控
3. 知识点 / 学生矩阵
4. 完整评分判断
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any

from backend.application.exam_observations import (
    build_exam_skill_observations,
    aggregate_group_skill_metrics,
    extract_evidence_rows
)
from backend.application.ports.learning_evidence import ApprovedEvidencePort
from backend.domain.portraits import LearningContext, ScoringManifest


class GroupPortraitService:
    """群体画像服务。"""

    def __init__(self, evidence_port: ApprovedEvidencePort):
        self.evidence_port = evidence_port

    def get_project_portrait(
        self,
        *,
        project_id: str,
        owner_user_id: int,
        subject_key: str | None = None
    ) -> dict[str, Any]:
        """获取项目群体画像。

        Returns:
            {
                "project_id": str,
                "owner_user_id": int,
                "subject_key": str | None,
                "coverage": {
                    "submitted_student_count": int,
                    "reviewed_student_count": int,
                    "legacy_unfrozen_count": int,
                    "review_coverage_ratio": float | None
                },
                "exam_overview": {
                    "mean_score_ratio": float | None,
                    "median_score_ratio": float | None,
                    "complete_scoring_student_count": int,
                    "score_distribution": [...]
                },
                "skill_metrics": [
                    {
                        "skill_id": str,
                        "skill_name": str,
                        "mean_value": float | None,
                        "student_count": int,
                        "coverage_ratio": float,
                        "low_performance_count": int,
                        "high_performance_count": int,
                        "risk_level": "low" | "medium" | "high"
                    }
                ],
                "metadata": {
                    "schema_version": "group_portrait_v1",
                    "algorithm_version": "student_equal_weight_v1",
                    "generated_at": str,
                    "source_hash": str,
                    "revision_cutoff": int
                },
                "version_token": str
            }
        """
        # 1. 统计覆盖率
        coverage_stats = self.evidence_port.count_project_submission_coverage(
            project_id=project_id,
            owner_user_id=owner_user_id
        )

        submitted = coverage_stats["submitted_student_count"]
        reviewed = coverage_stats["reviewed_student_count"]

        coverage = {
            **coverage_stats,
            "review_coverage_ratio": reviewed / submitted if submitted > 0 else None
        }

        # 2. 批量读取已审核证据
        approved_evidence = self.evidence_port.get_project_approved_evidence(
            project_id=project_id,
            owner_user_id=owner_user_id,
            subject_key=subject_key
        )

        if not approved_evidence:
            # 无有效证据
            return {
                "project_id": project_id,
                "owner_user_id": owner_user_id,
                "subject_key": subject_key,
                "coverage": coverage,
                "exam_overview": {"status": "insufficient_evidence"},
                "skill_metrics": [],
                "metadata": self._build_metadata(approved_evidence),
                "version_token": self._compute_version_token(project_id, approved_evidence)
            }

        # 3. 构建每个学生的观测
        student_observations = {}
        student_contexts = {}
        all_excluded = []

        for student_pk, evidence in approved_evidence.items():
            evidence_json = evidence["evidence_json"]
            rows = extract_evidence_rows(evidence_json)

            observations, excluded, scale_policy = build_exam_skill_observations(
                rows,
                skill_name_resolver=None  # 暂时不使用自定义名称解析
            )

            student_observations[student_pk] = observations
            all_excluded.extend(excluded)

            # 提取或构建上下文
            if evidence.get("learning_context_json"):
                student_contexts[student_pk] = LearningContext.from_dict(
                    evidence["learning_context_json"]
                )

        # 4. 群体聚合（学生等权）
        skill_metrics = aggregate_group_skill_metrics(student_observations)

        # 添加覆盖率和风险等级
        for skill_id, metric in skill_metrics.items():
            metric["coverage_ratio"] = metric["student_count"] / reviewed if reviewed > 0 else 0

            mean_val = metric["mean_value"]
            low_count = metric["low_performance_count"]

            if mean_val is None:
                metric["risk_level"] = "unknown"
            elif mean_val < 0.4 or low_count >= max(3, reviewed * 0.5):
                metric["risk_level"] = "high"
            elif mean_val < 0.7 or low_count > 0:
                metric["risk_level"] = "medium"
            else:
                metric["risk_level"] = "low"

        # 5. 考试概览（暂不实现完整评分判断，后续补充）
        exam_overview = {
            "status": "partial_implementation",
            "mean_score_ratio": None,
            "median_score_ratio": None,
            "complete_scoring_student_count": 0,
            "score_distribution": []
        }

        # 6. 构建响应
        return {
            "project_id": project_id,
            "owner_user_id": owner_user_id,
            "subject_key": subject_key,
            "coverage": coverage,
            "exam_overview": exam_overview,
            "skill_metrics": sorted(
                skill_metrics.values(),
                key=lambda x: (x["mean_value"] if x["mean_value"] is not None else 1, x["skill_id"])
            ),
            "metadata": self._build_metadata(approved_evidence),
            "version_token": self._compute_version_token(project_id, approved_evidence)
        }

    def _build_metadata(self, approved_evidence: dict) -> dict[str, Any]:
        """构建元数据。"""
        from datetime import datetime, timezone

        revision_ids = [e["revision_id"] for e in approved_evidence.values()]

        return {
            "schema_version": "group_portrait_v1",
            "algorithm_version": "student_equal_weight_v1",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "source_hash": self._compute_source_hash(approved_evidence),
            "revision_cutoff": max(revision_ids) if revision_ids else 0
        }

    def _compute_source_hash(self, approved_evidence: dict) -> str:
        """计算来源指纹（包含选中的审核修订）。"""
        from backend.domain.learning_evidence import canonical_payload_hash

        # 简化实现：使用 revision_id 列表的哈希
        revision_ids = sorted(e["revision_id"] for e in approved_evidence.values())
        return canonical_payload_hash({"revisions": revision_ids})

    def _compute_version_token(self, project_id: str, approved_evidence: dict) -> str:
        """生成版本令牌。"""
        from backend.domain.portraits import PortraitVersionToken
        from datetime import datetime, timezone

        token = PortraitVersionToken(
            source_hash=self._compute_source_hash(approved_evidence),
            revision_cutoff=max((e["revision_id"] for e in approved_evidence.values()), default=0),
            scope={"project_id": project_id},
            generated_at=datetime.now(timezone.utc).isoformat()
        )
        return token.to_token_string()
