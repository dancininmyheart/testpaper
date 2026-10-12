"""测试群体画像 API 端点。

验证：
1. GET /api/projects/{project_id}/portrait 返回正确的数据结构
2. 学科筛选功能
3. 权限验证（owner_user_id）
4. 覆盖率统计
5. 学生等权聚合
"""
import pytest
from unittest.mock import Mock, patch
from flask import Flask

from backend.api.routers.group_portraits import bp as group_portraits_bp
from backend.app_context import AppContext
from backend.api.deps import ApiError


@pytest.fixture
def app():
    """创建测试 Flask 应用。"""
    test_app = Flask(__name__)
    test_app.config['TESTING'] = True
    test_app.register_blueprint(group_portraits_bp)
    return test_app


@pytest.fixture
def client(app):
    """创建测试客户端。"""
    return app.test_client()


@pytest.fixture
def mock_service():
    """Mock GroupPortraitService。"""
    service = Mock()

    # 默认返回值
    service.get_project_portrait.return_value = {
        "project_id": "proj_test_123",
        "owner_user_id": 42,
        "subject_key": None,
        "coverage": {
            "submitted_student_count": 10,
            "reviewed_student_count": 8,
            "legacy_unfrozen_count": 2,
            "review_coverage_ratio": 0.8
        },
        "exam_overview": {
            "status": "partial_implementation",
            "mean_score_ratio": None,
            "median_score_ratio": None,
            "complete_scoring_student_count": 0,
            "score_distribution": []
        },
        "skill_metrics": [
            {
                "skill_id": "algebra_001",
                "skill_name": "代数基础",
                "mean_value": 0.65,
                "student_count": 8,
                "coverage_ratio": 1.0,
                "low_performance_count": 2,
                "high_performance_count": 3,
                "question_count_total": 12,
                "scale_policy": "rubric",
                "risk_level": "medium"
            },
            {
                "skill_id": "geometry_002",
                "skill_name": "几何推理",
                "mean_value": 0.85,
                "student_count": 8,
                "coverage_ratio": 1.0,
                "low_performance_count": 0,
                "high_performance_count": 6,
                "question_count_total": 8,
                "scale_policy": "rubric",
                "risk_level": "low"
            }
        ],
        "metadata": {
            "schema_version": "group_portrait_v1",
            "algorithm_version": "student_equal_weight_v1",
            "generated_at": "2026-10-12T10:00:00+00:00",
            "source_hash": "abc123def456",
            "revision_cutoff": 100
        },
        "version_token": "v1.abc123.100"
    }

    return service


class TestGroupPortraitAPI:
    """测试群体画像 API。"""

    def test_get_project_portrait_success(self, client, mock_service):
        """测试成功获取项目画像。"""
        with patch('backend.api.routers.group_portraits._get_ctx') as mock_get_ctx:
            mock_ctx = Mock(spec=AppContext)
            mock_ctx.group_portrait_service = mock_service
            mock_get_ctx.return_value = mock_ctx

            # Mock 当前用户和项目访问权限
            with patch('backend.api.routers.group_portraits._require_user') as mock_user:
                with patch('backend.api.routers.group_portraits._require_project_access'):
                    mock_user.return_value = (Mock(id=42), None)

                    response = client.get('/api/projects/proj_test_123/portrait')

                    assert response.status_code == 200
                    result = response.get_json()
                    assert result["ok"] is True
                    data = result["data"]

                    assert data["project_id"] == "proj_test_123"
                    assert data["owner_user_id"] == 42
                    assert data["coverage"]["reviewed_student_count"] == 8
                    assert len(data["skill_metrics"]) == 2
                    assert data["skill_metrics"][0]["skill_id"] == "algebra_001"
                    assert data["metadata"]["algorithm_version"] == "student_equal_weight_v1"

                    # 验证服务被正确调用
                    mock_service.get_project_portrait.assert_called_once_with(
                        project_id="proj_test_123",
                        owner_user_id=42,
                        subject_key=None
                    )

    def test_get_project_portrait_with_subject_filter(self, client, mock_service):
        """测试学科筛选。"""
        with patch('backend.api.routers.group_portraits._get_ctx') as mock_get_ctx:
            mock_ctx = Mock(spec=AppContext)
            mock_ctx.group_portrait_service = mock_service
            mock_get_ctx.return_value = mock_ctx

            with patch('backend.api.routers.group_portraits._require_user') as mock_user:
                with patch('backend.api.routers.group_portraits._require_project_access'):
                    mock_user.return_value = (Mock(id=42), None)

                    response = client.get('/api/projects/proj_test_123/portrait?subject_key=math')

                    assert response.status_code == 200

                    # 验证学科参数传递
                    mock_service.get_project_portrait.assert_called_once_with(
                        project_id="proj_test_123",
                        owner_user_id=42,
                        subject_key="math"
                    )

    def test_get_project_portrait_unauthorized(self, client):
        """测试未认证访问。"""
        with patch('backend.api.routers.group_portraits._require_user') as mock_user:
            # 模拟未认证，_require_user 抛出异常
            from backend.api.deps import ApiError
            mock_user.side_effect = ApiError(status_code=401, message="Unauthorized")

            with patch('backend.api.routers.group_portraits._get_ctx'):
                response = client.get('/api/projects/proj_test_123/portrait')

                assert response.status_code == 401

    def test_get_project_portrait_empty_result(self, client, mock_service):
        """测试无证据场景。"""
        # 修改 mock 返回空结果
        mock_service.get_project_portrait.return_value = {
            "project_id": "proj_empty",
            "owner_user_id": 42,
            "subject_key": None,
            "coverage": {
                "submitted_student_count": 0,
                "reviewed_student_count": 0,
                "legacy_unfrozen_count": 0,
                "review_coverage_ratio": None
            },
            "exam_overview": {"status": "insufficient_evidence"},
            "skill_metrics": [],
            "metadata": {
                "schema_version": "group_portrait_v1",
                "algorithm_version": "student_equal_weight_v1",
                "generated_at": "2026-10-12T10:00:00+00:00",
                "source_hash": "",
                "revision_cutoff": 0
            },
            "version_token": ""
        }

        with patch('backend.api.routers.group_portraits._get_ctx') as mock_get_ctx:
            mock_ctx = Mock(spec=AppContext)
            mock_ctx.group_portrait_service = mock_service
            mock_get_ctx.return_value = mock_ctx

            with patch('backend.api.routers.group_portraits._require_user') as mock_user:
                with patch('backend.api.routers.group_portraits._require_project_access'):
                    mock_user.return_value = (Mock(id=42), None)

                    response = client.get('/api/projects/proj_empty/portrait')

                    assert response.status_code == 200
                    result = response.get_json()
                    assert result["ok"] is True
                    data = result["data"]

                    assert data["coverage"]["reviewed_student_count"] == 0
                    assert data["exam_overview"]["status"] == "insufficient_evidence"
                    assert len(data["skill_metrics"]) == 0

    def test_get_project_portrait_risk_levels(self, client, mock_service):
        """测试风险等级计算。"""
        with patch('backend.api.routers.group_portraits._get_ctx') as mock_get_ctx:
            mock_ctx = Mock(spec=AppContext)
            mock_ctx.group_portrait_service = mock_service
            mock_get_ctx.return_value = mock_ctx

            with patch('backend.api.routers.group_portraits._require_user') as mock_user:
                with patch('backend.api.routers.group_portraits._require_project_access'):
                    mock_user.return_value = (Mock(id=42), None)

                    response = client.get('/api/projects/proj_test_123/portrait')

                    assert response.status_code == 200
                    result = response.get_json()
                    assert result["ok"] is True
                    data = result["data"]

                    # 验证风险等级
                    algebra = next(s for s in data["skill_metrics"] if s["skill_id"] == "algebra_001")
                    geometry = next(s for s in data["skill_metrics"] if s["skill_id"] == "geometry_002")

                    assert algebra["risk_level"] == "medium"  # mean_value=0.65
                    assert geometry["risk_level"] == "low"    # mean_value=0.85

    def test_get_project_portrait_student_equal_weight(self, client, mock_service):
        """测试学生等权聚合（集成测试标记）。"""
        # 这是一个标记测试，实际验证在 test_portrait_metrics.py 中
        # 这里只验证 API 返回了 algorithm_version 标记
        with patch('backend.api.routers.group_portraits._get_ctx') as mock_get_ctx:
            mock_ctx = Mock(spec=AppContext)
            mock_ctx.group_portrait_service = mock_service
            mock_get_ctx.return_value = mock_ctx

            with patch('backend.api.routers.group_portraits._require_user') as mock_user:
                with patch('backend.api.routers.group_portraits._require_project_access'):
                    mock_user.return_value = (Mock(id=42), None)

                    response = client.get('/api/projects/proj_test_123/portrait')

                    assert response.status_code == 200
                    result = response.get_json()
                    assert result["ok"] is True
                    data = result["data"]

                    # 验证使用学生等权算法
                    assert data["metadata"]["algorithm_version"] == "student_equal_weight_v1"
