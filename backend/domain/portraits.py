"""群体画像与时序画像的领域模型和契约。

提供作用域、指标、比较资格的类型定义和校验规则。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from backend.domain.learning_evidence import canonical_payload_hash


# 比较状态枚举
ComparisonStatus = Literal["comparable", "insufficient_evidence", "not_comparable"]

# 比较失败原因代码
ComparisonReasonCode = Literal[
    "different_subject",
    "incompatible_scale",
    "skill_definition_changed",
    "coverage_changed",
    "insufficient_time_precision",
    "unknown_context",
    "insufficient_observations",
    "same_observation"
]

# 时间精度
TimePrecision = Literal["minute", "hour", "day", "unknown"]


@dataclass(frozen=True)
class LearningScope:
    """学习证据的作用域定义。

    明确学科、知识点定义版本、观测类型，确保统计口径一致。
    """
    subject_key: str | None  # None = 跨学科或未知
    skill_namespace: str | None  # 知识点定义版本，None = 未指定
    observation_type: str = "exam"  # exam | practice | homework

    def __post_init__(self):
        if self.observation_type not in {"exam", "practice", "homework"}:
            raise ValueError(f"Invalid observation_type: {self.observation_type}")

    def is_compatible_with(self, other: LearningScope) -> tuple[bool, list[ComparisonReasonCode]]:
        """检查两个作用域是否可比较。"""
        reasons: list[ComparisonReasonCode] = []

        # 学科必须相同（None 视为不同）
        if self.subject_key != other.subject_key:
            reasons.append("different_subject")

        # 知识点定义版本必须相同或显式等价
        if self.skill_namespace != other.skill_namespace:
            reasons.append("skill_definition_changed")

        # 观测类型应该相同
        if self.observation_type != other.observation_type:
            # 暂不严格禁止，但记录差异
            pass

        return len(reasons) == 0, reasons


@dataclass(frozen=True)
class ScoringManifest:
    """评分量尺与题目清单的快照。

    记录当次考试的题目结构、分值设置，用于判断跨考试比较资格。
    """
    manifest_hash: str  # 题目ID、max_score、小题结构的哈希
    scale_policy: str  # "rubric" | "binary" | "equal_fraction_mixed_rubrics"
    question_count: int
    total_max_score: float | None  # 全卷总分，None = 无法确定完整评分

    def is_compatible_with(self, other: ScoringManifest) -> tuple[bool, list[ComparisonReasonCode]]:
        """检查两个量尺是否可比较。"""
        reasons: list[ComparisonReasonCode] = []

        # 不同量尺策略不可直接比较
        if self.scale_policy != other.scale_policy:
            reasons.append("incompatible_scale")

        # manifest 完全不同可能表示题目结构变化
        if self.manifest_hash != other.manifest_hash:
            # 不直接判定为不可比，但需要审查覆盖范围
            pass

        return len(reasons) == 0, reasons


@dataclass(frozen=True)
class LearningContext:
    """冻结的学习画像上下文。

    记录证据产生时的学科、知识点定义、量尺版本，用于：
    1. 判断跨考试比较资格
    2. 追溯历史证据的解释依据
    3. 版本化查询的一致性保证
    """
    student_pk: int
    subject_key: str | None
    skill_namespace: str | None
    scoring_manifest: ScoringManifest
    observed_at: str  # ISO timestamp
    observed_at_precision: TimePrecision

    def to_dict(self) -> dict[str, Any]:
        """序列化为 JSON（存储到 learning_context_json 字段）。"""
        return {
            "student_pk": self.student_pk,
            "subject_key": self.subject_key,
            "skill_namespace": self.skill_namespace,
            "scoring_manifest": {
                "manifest_hash": self.scoring_manifest.manifest_hash,
                "scale_policy": self.scoring_manifest.scale_policy,
                "question_count": self.scoring_manifest.question_count,
                "total_max_score": self.scoring_manifest.total_max_score,
            },
            "observed_at": self.observed_at,
            "observed_at_precision": self.observed_at_precision,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LearningContext:
        """从 JSON 反序列化。"""
        manifest_data = data["scoring_manifest"]
        return cls(
            student_pk=data["student_pk"],
            subject_key=data.get("subject_key"),
            skill_namespace=data.get("skill_namespace"),
            scoring_manifest=ScoringManifest(
                manifest_hash=manifest_data["manifest_hash"],
                scale_policy=manifest_data["scale_policy"],
                question_count=manifest_data["question_count"],
                total_max_score=manifest_data.get("total_max_score"),
            ),
            observed_at=data["observed_at"],
            observed_at_precision=data["observed_at_precision"],
        )

    def compute_hash(self) -> str:
        """计算上下文指纹（存储到 context_hash 字段）。"""
        return canonical_payload_hash(self.to_dict())


@dataclass(frozen=True)
class SkillObservation:
    """单次考试中，某学生在某知识点上的观测得分。

    复用 learning_aggregation 的考试级聚合逻辑，确保群体/个人统计口径一致。
    """
    skill_id: str
    skill_name: str
    value: float  # 得分率 [0, 1]
    question_count: int  # 有效评分点数
    coarse_attribution: bool  # 多知识点且无 skill_weights 时为 True
    scale_policy: str

    def __post_init__(self):
        if not 0 <= self.value <= 1:
            raise ValueError(f"Skill observation value must be in [0, 1], got {self.value}")
        if self.question_count < 1:
            raise ValueError(f"Question count must be >= 1, got {self.question_count}")


@dataclass(frozen=True)
class ComparisonQualification:
    """两次观测的比较资格判断结果。"""
    status: ComparisonStatus
    reason_codes: list[ComparisonReasonCode]
    message: str  # 人类可读的说明

    @classmethod
    def comparable(cls) -> ComparisonQualification:
        return cls(status="comparable", reason_codes=[], message="两次观测可比较")

    @classmethod
    def insufficient(cls, message: str = "证据不足") -> ComparisonQualification:
        return cls(
            status="insufficient_evidence",
            reason_codes=["insufficient_observations"],
            message=message
        )

    @classmethod
    def not_comparable(cls, reasons: list[ComparisonReasonCode], message: str) -> ComparisonQualification:
        return cls(status="not_comparable", reason_codes=reasons, message=message)


@dataclass(frozen=True)
class PortraitVersionToken:
    """画像查询的版本令牌。

    用于保证关联查询（概览 → 明细 → 证据）的一致性。
    """
    source_hash: str  # 包含选中的审核修订 + 冻结上下文
    revision_cutoff: int  # 截至的最大 revision_id
    scope: dict[str, Any]  # 查询范围（project_id / student_id / subject_key 等）
    generated_at: str  # ISO timestamp

    def to_token_string(self) -> str:
        """编码为 URL 安全的字符串。"""
        payload = {
            "source_hash": self.source_hash,
            "revision_cutoff": self.revision_cutoff,
            "scope": self.scope,
            "generated_at": self.generated_at,
        }
        # 简化实现：使用哈希代替完整 payload（生产环境应使用 JWT 或类似机制）
        return canonical_payload_hash(payload)

    @classmethod
    def parse(cls, token_string: str, expected_scope: dict[str, Any]) -> PortraitVersionToken | None:
        """解析令牌（简化实现，生产环境需完整验证）。

        当前返回 None 表示无法验证，调用方应要求刷新。
        """
        # TODO: 完整实现需要反序列化并验证签名
        return None


def validate_skill_weights(weights: dict[str, float], skill_ids: list[str]) -> bool:
    """验证 skill_weights 是否合法：

    1. 所有 skill_ids 都有权重
    2. 权重和为 1（允许 1e-8 误差）
    3. 所有权重非负
    """
    if set(weights.keys()) != set(skill_ids):
        return False

    if any(w < 0 for w in weights.values()):
        return False

    total = sum(weights.values())
    if abs(total - 1.0) > 1e-8:
        return False

    return True
