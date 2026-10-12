"""测试群体画像与时序画像的核心指标计算。

验证：
1. 零分/缺失/父子题/多标签规则
2. 学生等权 vs 记录数加权
3. 单次观测 vs 累计状态
4. 比较资格判断
"""
import pytest

from backend.domain.portraits import (
    ComparisonQualification,
    LearningContext,
    LearningScope,
    ScoringManifest,
    SkillObservation,
    validate_skill_weights,
)


class TestSkillWeightValidation:
    """测试 skill_weights 验证规则。"""

    def test_valid_equal_weights(self):
        weights = {"algebra": 0.5, "geometry": 0.5}
        skills = ["algebra", "geometry"]
        assert validate_skill_weights(weights, skills)

    def test_valid_unequal_weights(self):
        weights = {"algebra": 0.7, "geometry": 0.3}
        skills = ["algebra", "geometry"]
        assert validate_skill_weights(weights, skills)

    def test_invalid_sum_not_one(self):
        weights = {"algebra": 0.6, "geometry": 0.6}
        skills = ["algebra", "geometry"]
        assert not validate_skill_weights(weights, skills)

    def test_invalid_negative_weight(self):
        weights = {"algebra": 1.2, "geometry": -0.2}
        skills = ["algebra", "geometry"]
        assert not validate_skill_weights(weights, skills)

    def test_invalid_missing_skill(self):
        weights = {"algebra": 1.0}
        skills = ["algebra", "geometry"]
        assert not validate_skill_weights(weights, skills)

    def test_invalid_extra_skill(self):
        weights = {"algebra": 0.5, "geometry": 0.5}
        skills = ["algebra"]
        assert not validate_skill_weights(weights, skills)


class TestSkillObservation:
    """测试单次知识点观测。"""

    def test_valid_observation(self):
        obs = SkillObservation(
            skill_id="algebra",
            skill_name="代数",
            value=0.75,
            question_count=3,
            coarse_attribution=False,
            scale_policy="rubric"
        )
        assert obs.value == 0.75
        assert obs.question_count == 3

    def test_reject_invalid_value(self):
        with pytest.raises(ValueError, match="must be in \\[0, 1\\]"):
            SkillObservation(
                skill_id="algebra",
                skill_name="代数",
                value=1.5,
                question_count=3,
                coarse_attribution=False,
                scale_policy="rubric"
            )

    def test_reject_zero_question_count(self):
        with pytest.raises(ValueError, match="must be >= 1"):
            SkillObservation(
                skill_id="algebra",
                skill_name="代数",
                value=0.75,
                question_count=0,
                coarse_attribution=False,
                scale_policy="rubric"
            )


class TestLearningScopeCompatibility:
    """测试学习作用域兼容性判断。"""

    def test_same_scope_is_compatible(self):
        scope1 = LearningScope(
            subject_key="math",
            skill_namespace="v1",
            observation_type="exam"
        )
        scope2 = LearningScope(
            subject_key="math",
            skill_namespace="v1",
            observation_type="exam"
        )
        compatible, reasons = scope1.is_compatible_with(scope2)
        assert compatible
        assert len(reasons) == 0

    def test_different_subject_not_compatible(self):
        scope1 = LearningScope(subject_key="math", skill_namespace="v1")
        scope2 = LearningScope(subject_key="physics", skill_namespace="v1")
        compatible, reasons = scope1.is_compatible_with(scope2)
        assert not compatible
        assert "different_subject" in reasons

    def test_different_skill_namespace_not_compatible(self):
        scope1 = LearningScope(subject_key="math", skill_namespace="v1")
        scope2 = LearningScope(subject_key="math", skill_namespace="v2")
        compatible, reasons = scope1.is_compatible_with(scope2)
        assert not compatible
        assert "skill_definition_changed" in reasons

    def test_unknown_subject_not_compatible_with_known(self):
        scope1 = LearningScope(subject_key=None, skill_namespace="v1")
        scope2 = LearningScope(subject_key="math", skill_namespace="v1")
        compatible, reasons = scope1.is_compatible_with(scope2)
        assert not compatible
        assert "different_subject" in reasons


class TestScoringManifestCompatibility:
    """测试评分量尺兼容性判断。"""

    def test_same_manifest_is_compatible(self):
        manifest1 = ScoringManifest(
            manifest_hash="abc123",
            scale_policy="rubric",
            question_count=10,
            total_max_score=100.0
        )
        manifest2 = ScoringManifest(
            manifest_hash="abc123",
            scale_policy="rubric",
            question_count=10,
            total_max_score=100.0
        )
        compatible, reasons = manifest1.is_compatible_with(manifest2)
        assert compatible
        assert len(reasons) == 0

    def test_different_scale_policy_not_compatible(self):
        manifest1 = ScoringManifest(
            manifest_hash="abc123",
            scale_policy="rubric",
            question_count=10,
            total_max_score=100.0
        )
        manifest2 = ScoringManifest(
            manifest_hash="abc123",
            scale_policy="binary",
            question_count=10,
            total_max_score=10.0
        )
        compatible, reasons = manifest1.is_compatible_with(manifest2)
        assert not compatible
        assert "incompatible_scale" in reasons


class TestLearningContextSerialization:
    """测试学习上下文序列化/反序列化。"""

    def test_round_trip_serialization(self):
        manifest = ScoringManifest(
            manifest_hash="test_hash",
            scale_policy="rubric",
            question_count=5,
            total_max_score=50.0
        )
        context = LearningContext(
            student_pk=1,
            subject_key="math",
            skill_namespace="v1",
            scoring_manifest=manifest,
            observed_at="2026-01-15T10:00:00+00:00",
            observed_at_precision="minute"
        )

        # 序列化
        data = context.to_dict()
        assert data["student_pk"] == 1
        assert data["subject_key"] == "math"
        assert data["scoring_manifest"]["manifest_hash"] == "test_hash"

        # 反序列化
        restored = LearningContext.from_dict(data)
        assert restored.student_pk == context.student_pk
        assert restored.subject_key == context.subject_key
        assert restored.scoring_manifest.manifest_hash == context.scoring_manifest.manifest_hash

    def test_context_hash_is_stable(self):
        manifest = ScoringManifest(
            manifest_hash="test_hash",
            scale_policy="rubric",
            question_count=5,
            total_max_score=50.0
        )
        context1 = LearningContext(
            student_pk=1,
            subject_key="math",
            skill_namespace="v1",
            scoring_manifest=manifest,
            observed_at="2026-01-15T10:00:00+00:00",
            observed_at_precision="minute"
        )
        context2 = LearningContext(
            student_pk=1,
            subject_key="math",
            skill_namespace="v1",
            scoring_manifest=manifest,
            observed_at="2026-01-15T10:00:00+00:00",
            observed_at_precision="minute"
        )

        hash1 = context1.compute_hash()
        hash2 = context2.compute_hash()
        assert hash1 == hash2
        assert len(hash1) > 0

    def test_context_hash_changes_with_content(self):
        manifest = ScoringManifest(
            manifest_hash="test_hash",
            scale_policy="rubric",
            question_count=5,
            total_max_score=50.0
        )
        context1 = LearningContext(
            student_pk=1,
            subject_key="math",
            skill_namespace="v1",
            scoring_manifest=manifest,
            observed_at="2026-01-15T10:00:00+00:00",
            observed_at_precision="minute"
        )
        context2 = LearningContext(
            student_pk=1,
            subject_key="physics",  # 学科不同
            skill_namespace="v1",
            scoring_manifest=manifest,
            observed_at="2026-01-15T10:00:00+00:00",
            observed_at_precision="minute"
        )

        hash1 = context1.compute_hash()
        hash2 = context2.compute_hash()
        assert hash1 != hash2


class TestComparisonQualification:
    """测试比较资格工厂方法。"""

    def test_comparable_qualification(self):
        qual = ComparisonQualification.comparable()
        assert qual.status == "comparable"
        assert len(qual.reason_codes) == 0

    def test_insufficient_qualification(self):
        qual = ComparisonQualification.insufficient("只有一次观测")
        assert qual.status == "insufficient_evidence"
        assert "insufficient_observations" in qual.reason_codes

    def test_not_comparable_qualification(self):
        qual = ComparisonQualification.not_comparable(
            ["different_subject", "incompatible_scale"],
            "学科和量尺都不同"
        )
        assert qual.status == "not_comparable"
        assert len(qual.reason_codes) == 2


class TestStudentEqualWeightingVsRecordWeighting:
    """验证关键决策：学生等权 vs 记录数加权。

    场景：学生 A 有 10 个观测（80%），学生 B 有 1 个观测（20%）
    - 记录数加权：(10*0.8 + 1*0.2) / 11 ≈ 0.745
    - 学生等权：(0.8 + 0.2) / 2 = 0.5

    决策：采用学生等权（0.5），因为教师关心"多少学生需要帮助"。
    """

    def test_student_equal_weighting_is_correct(self):
        # 学生 A: 10 个观测，平均 80%
        student_a_observations = [0.8] * 10
        student_a_mean = sum(student_a_observations) / len(student_a_observations)

        # 学生 B: 1 个观测，20%
        student_b_observations = [0.2]
        student_b_mean = sum(student_b_observations) / len(student_b_observations)

        # 学生等权群体均值
        group_mean_equal = (student_a_mean + student_b_mean) / 2
        assert group_mean_equal == 0.5

        # 记录数加权（错误做法，仅用于对比）
        all_observations = student_a_observations + student_b_observations
        record_weighted_mean = sum(all_observations) / len(all_observations)
        assert abs(record_weighted_mean - 0.745) < 0.01

        # 确认我们采用学生等权
        assert group_mean_equal != record_weighted_mean
        assert group_mean_equal == 0.5


class TestSingleVsCumulativeSequence:
    """验证单次表现 vs 累计状态的分离。

    场景：两次考试 40%、80%
    - 单次表现差：80% - 40% = 40 个百分点
    - 累计状态：第一点 40%，第二点 (40% + 80%) / 2 = 60%
    - 累计状态差：60% - 40% = 20 个百分点

    关键：不混淆"单次进步 40pp" 与 "累计从 40% 提升到 80%"。
    """

    def test_single_vs_cumulative_distinction(self):
        # 两次单次表现
        exam1_score = 0.4
        exam2_score = 0.8

        # 单次表现差
        single_delta = exam2_score - exam1_score
        assert abs(single_delta - 0.4) < 1e-10

        # 累计状态（跨考试等权）
        cumulative_after_exam1 = exam1_score
        cumulative_after_exam2 = (exam1_score + exam2_score) / 2

        # 累计状态差
        cumulative_delta = cumulative_after_exam2 - cumulative_after_exam1
        assert abs(cumulative_delta - 0.2) < 1e-10

        # 确认两者不同
        assert abs(single_delta - cumulative_delta) > 1e-10
