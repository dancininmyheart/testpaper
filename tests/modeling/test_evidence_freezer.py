"""测试证据冻结服务 — Phase A1。

验证学习上下文冻结逻辑：
1. 从证据中提取 ScoringManifest
2. 构建并序列化 LearningContext
3. 计算稳定的 context_hash
4. 回填历史证据
"""
import pytest
import json

from backend.application.evidence_freezer import (
    freeze_learning_context,
    update_approved_revision_context,
    backfill_legacy_contexts,
)
from backend.domain.portraits import LearningContext


class TestFreezeLearningContext:
    """测试学习上下文冻结。"""

    def test_freeze_extracts_manifest_from_evidence(self):
        """验证从证据中正确提取 ScoringManifest。"""
        evidence_json = {
            "questions": [
                {"question_id": "q1", "max_score": 10.0},
                {"question_id": "q2", "max_score": 15.0},
                {"question_id": "q3", "max_score": 25.0},
            ]
        }

        context_dict, context_hash = freeze_learning_context(
            student_pk=1,
            project_id="proj_001",
            evidence_json=evidence_json,
            subject_key="math",
            skill_namespace="v1",
            observed_at="2026-01-15T10:00:00Z",
            observed_at_precision="minute"
        )

        # 验证 manifest
        manifest = context_dict["scoring_manifest"]
        assert manifest["question_count"] == 3
        assert manifest["total_max_score"] == 50.0
        assert manifest["scale_policy"] == "rubric"
        assert len(manifest["manifest_hash"]) == 16  # SHA-256 前 16 字符

        # 验证 context
        assert context_dict["student_pk"] == 1
        assert context_dict["subject_key"] == "math"
        assert context_dict["skill_namespace"] == "v1"
        assert context_dict["observed_at"] == "2026-01-15T10:00:00Z"

        # 验证 hash 存在
        assert len(context_hash) > 0

    def test_context_hash_is_stable(self):
        """验证相同输入产生相同 hash。"""
        evidence_json = {
            "questions": [
                {"question_id": "q1", "max_score": 10.0},
                {"question_id": "q2", "max_score": 15.0},
            ]
        }

        _, hash1 = freeze_learning_context(
            student_pk=1,
            project_id="proj_001",
            evidence_json=evidence_json,
            subject_key="math",
            skill_namespace="v1",
            observed_at="2026-01-15T10:00:00Z"
        )

        _, hash2 = freeze_learning_context(
            student_pk=1,
            project_id="proj_001",
            evidence_json=evidence_json,
            subject_key="math",
            skill_namespace="v1",
            observed_at="2026-01-15T10:00:00Z"
        )

        assert hash1 == hash2

    def test_context_hash_changes_with_content(self):
        """验证不同输入产生不同 hash。"""
        evidence_json = {
            "questions": [
                {"question_id": "q1", "max_score": 10.0},
            ]
        }

        _, hash_math = freeze_learning_context(
            student_pk=1,
            project_id="proj_001",
            evidence_json=evidence_json,
            subject_key="math",
            skill_namespace="v1",
            observed_at="2026-01-15T10:00:00Z"
        )

        _, hash_physics = freeze_learning_context(
            student_pk=1,
            project_id="proj_001",
            evidence_json=evidence_json,
            subject_key="physics",  # 学科不同
            skill_namespace="v1",
            observed_at="2026-01-15T10:00:00Z"
        )

        assert hash_math != hash_physics

    def test_manifest_hash_deterministic_with_question_order(self):
        """验证 manifest_hash 不受题目顺序影响（内部排序）。"""
        evidence_1 = {
            "questions": [
                {"question_id": "q1", "max_score": 10.0},
                {"question_id": "q2", "max_score": 15.0},
            ]
        }

        evidence_2 = {
            "questions": [
                {"question_id": "q2", "max_score": 15.0},
                {"question_id": "q1", "max_score": 10.0},
            ]
        }

        ctx1, _ = freeze_learning_context(
            student_pk=1,
            project_id="proj_001",
            evidence_json=evidence_1,
            subject_key="math",
            skill_namespace="v1",
            observed_at="2026-01-15T10:00:00Z"
        )

        ctx2, _ = freeze_learning_context(
            student_pk=1,
            project_id="proj_001",
            evidence_json=evidence_2,
            subject_key="math",
            skill_namespace="v1",
            observed_at="2026-01-15T10:00:00Z"
        )

        # manifest_hash 应该相同（内部按 question_id 排序）
        assert ctx1["scoring_manifest"]["manifest_hash"] == ctx2["scoring_manifest"]["manifest_hash"]

    def test_context_round_trip_serialization(self):
        """验证 LearningContext 序列化/反序列化一致性。"""
        evidence_json = {
            "questions": [
                {"question_id": "q1", "max_score": 10.0},
            ]
        }

        context_dict, _ = freeze_learning_context(
            student_pk=1,
            project_id="proj_001",
            evidence_json=evidence_json,
            subject_key="math",
            skill_namespace="v1",
            observed_at="2026-01-15T10:00:00Z"
        )

        # 反序列化
        restored = LearningContext.from_dict(context_dict)

        # 验证字段
        assert restored.student_pk == 1
        assert restored.subject_key == "math"
        assert restored.skill_namespace == "v1"
        assert restored.scoring_manifest.question_count == 1
        assert restored.scoring_manifest.total_max_score == 10.0

    def test_freeze_handles_empty_questions(self):
        """验证空题目列表的处理。"""
        evidence_json = {"questions": []}

        context_dict, _ = freeze_learning_context(
            student_pk=1,
            project_id="proj_001",
            evidence_json=evidence_json,
            subject_key="math",
            skill_namespace="v1",
            observed_at="2026-01-15T10:00:00Z"
        )

        manifest = context_dict["scoring_manifest"]
        assert manifest["question_count"] == 0
        assert manifest["total_max_score"] == 0.0

    def test_freeze_with_none_subject(self):
        """验证 subject_key=None 的情况（跨学科或未知学科）。"""
        evidence_json = {
            "questions": [
                {"question_id": "q1", "max_score": 10.0},
            ]
        }

        context_dict, _ = freeze_learning_context(
            student_pk=1,
            project_id="proj_001",
            evidence_json=evidence_json,
            subject_key=None,  # 学科未知
            skill_namespace="v1",
            observed_at="2026-01-15T10:00:00Z"
        )

        assert context_dict["subject_key"] is None


class TestUpdateApprovedRevisionContext:
    """测试更新已审核证据的上下文字段。"""

    def test_update_sets_context_fields(self, mock_db):
        """验证成功更新上下文字段。"""
        # Mock database with existing revision (context not yet set)
        mock_db.query_one_result = {"learning_context_json": None}

        context_dict = {
            "student_pk": 1,
            "subject_key": "math",
            "skill_namespace": "v1",
            "scoring_manifest": {
                "manifest_hash": "abc123",
                "scale_policy": "rubric",
                "question_count": 3,
                "total_max_score": 50.0
            },
            "observed_at": "2026-01-15T10:00:00Z",
            "observed_at_precision": "minute"
        }

        update_approved_revision_context(
            mock_db,
            revision_id=101,
            learning_context_json=context_dict,
            context_hash="hash_abc123"
        )

        # 验证 execute 调用
        assert mock_db.execute_called
        assert "UPDATE approved_report_revisions" in mock_db.last_sql
        assert mock_db.last_params[0] == json.dumps(context_dict, ensure_ascii=False)
        assert mock_db.last_params[1] == "hash_abc123"
        assert mock_db.last_params[2] == 101

    def test_update_skips_if_already_frozen(self, mock_db):
        """验证已冻结的证据不会被重复更新。"""
        # Mock database with already frozen context
        mock_db.query_one_result = {
            "learning_context_json": '{"student_pk": 1}'
        }

        context_dict = {"student_pk": 2}

        update_approved_revision_context(
            mock_db,
            revision_id=101,
            learning_context_json=context_dict,
            context_hash="new_hash"
        )

        # 验证没有调用 execute（跳过更新）
        assert not mock_db.execute_called

    def test_update_raises_if_revision_not_found(self, mock_db):
        """验证 revision 不存在时抛出异常。"""
        mock_db.query_one_result = None

        with pytest.raises(ValueError, match="Revision 999 not found"):
            update_approved_revision_context(
                mock_db,
                revision_id=999,
                learning_context_json={},
                context_hash="hash"
            )


@pytest.fixture
def mock_db():
    """Mock Database 对象。"""
    class MockDB:
        def __init__(self):
            self.query_one_result = None
            self.execute_called = False
            self.last_sql = ""
            self.last_params = ()

        def query_one(self, sql, params):
            self.last_sql = sql
            self.last_params = params
            return self.query_one_result

        def execute(self, sql, params):
            self.execute_called = True
            self.last_sql = sql
            self.last_params = params

    return MockDB()
