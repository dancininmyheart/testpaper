"""测试群体画像 API 端点。"""
import json
from unittest.mock import MagicMock, patch

import pytest

from backend.application.group_portrait_service import GroupPortraitService


@pytest.fixture
def mock_group_portrait_service():
    """Mock GroupPortraitService。"""
    service = MagicMock(spec=GroupPortraitService)
    service.get_project_portrait.return_value = {
        "project_id": "proj_123",
        "owner_user_id": 1,
        "subject_key": "math",
        "coverage": {
            "submitted_student_count": 30,
            "reviewed_student_count": 28,
            "legacy_unfrozen_count": 2,
            "review_coverage_ratio": 0.933,
        },
        "exam_overview": {
            "status": "sufficient_evidence",
            "mean_overall_mastery": 0.72,
            "std_overall_mastery": 0.15,
        },
        "skill_metrics": [
            {
                "skill_id": "algebra_linear_equations",
                "skill_name": "一元一次方程",
                "mean_value": 0.65,
                "std_value": 0.18,
                "student_count": 28,
                "question_count_total": 84,
                "risk_level": "medium",
                "evidence_strength": 0.93,
            },
            {
                "skill_id": "geometry_triangles",
                "skill_name": "三角形",
                "mean_value": 0.82,
                "std_value": 0.12,
                "student_count": 28,
                "question_count_total": 56,
                "risk_level": "low",
                "evidence_strength": 0.95,
            },
        ],
        "metadata": {
            "schema_version": "1.0.0",
            "algorithm_version": "student_equal_weighting_v1",
            "generated_at": "2026-10-12T10:30:00Z",
            "source_hash": "abc123def456",
            "revision_cutoff": 99,
        },
        "version_token": "v1_proj_123_1728731400",
    }
    return service


def test_get_project_portrait_success(client, mock_auth_user, mock_group_portrait_service):
    """测试成功获取群体画像。"""
    with patch.object(client.application.config["ctx"], "group_portrait_service", mock_group_portrait_service):
        response = client.get(
            "/api/projects/proj_123/portrait",
            headers={"Authorization": f"Bearer {mock_auth_user['token']}"},
        )

    assert response.status_code == 200
    data = response.get_json()
    assert data["ok"] is True
    assert data["data"]["project_id"] == "proj_123"
    assert data["data"]["coverage"]["reviewed_student_count"] == 28
    assert len(data["data"]["skill_metrics"]) == 2
    assert data["data"]["skill_metrics"][0]["skill_name"] == "一元一次方程"
    assert data["data"]["skill_metrics"][0]["risk_level"] == "medium"
    assert data["data"]["skill_metrics"][0]["total_question_count"] == 84

    # 验证服务调用参数
    mock_group_portrait_service.get_project_portrait.assert_called_once_with(
        project_id="proj_123",
        owner_user_id=mock_auth_user["user_id"],
        subject_key=None,
    )


def test_get_project_portrait_with_subject_filter(client, mock_auth_user, mock_group_portrait_service):
    """测试带学科筛选的群体画像。"""
    with patch.object(client.application.config["ctx"], "group_portrait_service", mock_group_portrait_service):
        response = client.get(
            "/api/projects/proj_123/portrait?subject_key=physics",
            headers={"Authorization": f"Bearer {mock_auth_user['token']}"},
        )

    assert response.status_code == 200
    data = response.get_json()
    assert data["ok"] is True

    # 验证 subject_key 参数传递
    mock_group_portrait_service.get_project_portrait.assert_called_once_with(
        project_id="proj_123",
        owner_user_id=mock_auth_user["user_id"],
        subject_key="physics",
    )


def test_get_project_portrait_insufficient_evidence(client, mock_auth_user, mock_group_portrait_service):
    """测试证据不足的情况。"""
    mock_group_portrait_service.get_project_portrait.return_value = {
        "project_id": "proj_123",
        "owner_user_id": 1,
        "subject_key": None,
        "coverage": {
            "submitted_student_count": 2,
            "reviewed_student_count": 1,
            "legacy_unfrozen_count": 0,
            "review_coverage_ratio": 0.5,
        },
        "exam_overview": {
            "status": "insufficient_evidence",
        },
        "skill_metrics": [],
        "metadata": {
            "schema_version": "1.0.0",
            "algorithm_version": "student_equal_weighting_v1",
            "generated_at": "2026-10-12T10:30:00Z",
            "source_hash": "abc123",
            "revision_cutoff": 1,
        },
        "version_token": "v1_proj_123_1728731400",
    }

    with patch.object(client.application.config["ctx"], "group_portrait_service", mock_group_portrait_service):
        response = client.get(
            "/api/projects/proj_123/portrait",
            headers={"Authorization": f"Bearer {mock_auth_user['token']}"},
        )

    assert response.status_code == 200
    data = response.get_json()
    assert data["ok"] is True
    assert data["data"]["exam_overview"]["status"] == "insufficient_evidence"
    assert len(data["data"]["skill_metrics"]) == 0


def test_get_project_portrait_no_evidence(client, mock_auth_user, mock_group_portrait_service):
    """测试完全无证据的情况。"""
    mock_group_portrait_service.get_project_portrait.return_value = {
        "project_id": "proj_123",
        "owner_user_id": 1,
        "subject_key": None,
        "coverage": {
            "submitted_student_count": 0,
            "reviewed_student_count": 0,
            "legacy_unfrozen_count": 0,
            "review_coverage_ratio": 0.0,
        },
        "exam_overview": {
            "status": "no_evidence",
        },
        "skill_metrics": [],
        "metadata": {
            "schema_version": "1.0.0",
            "algorithm_version": "student_equal_weighting_v1",
            "generated_at": "2026-10-12T10:30:00Z",
            "source_hash": "",
            "revision_cutoff": 0,
        },
        "version_token": "v1_proj_123_1728731400",
    }

    with patch.object(client.application.config["ctx"], "group_portrait_service", mock_group_portrait_service):
        response = client.get(
            "/api/projects/proj_123/portrait",
            headers={"Authorization": f"Bearer {mock_auth_user['token']}"},
        )

    assert response.status_code == 200
    data = response.get_json()
    assert data["ok"] is True
    assert data["data"]["exam_overview"]["status"] == "no_evidence"


def test_get_project_portrait_unauthorized(client):
    """测试未授权访问。"""
    response = client.get("/api/projects/proj_123/portrait")
    assert response.status_code == 401
    data = response.get_json()
    assert data["ok"] is False


def test_get_project_portrait_service_unavailable(client, mock_auth_user):
    """测试服务不可用。"""
    with patch.object(client.application.config["ctx"], "group_portrait_service", None):
        response = client.get(
            "/api/projects/proj_123/portrait",
            headers={"Authorization": f"Bearer {mock_auth_user['token']}"},
        )

    assert response.status_code == 503
    data = response.get_json()
    assert data["ok"] is False
    assert data["error"]["code"] == "SERVICE_UNAVAILABLE"


def test_get_project_portrait_invalid_project(client, mock_auth_user, mock_group_portrait_service):
    """测试无效的项目 ID。"""
    mock_group_portrait_service.get_project_portrait.side_effect = ValueError("项目不存在")

    with patch.object(client.application.config["ctx"], "group_portrait_service", mock_group_portrait_service):
        response = client.get(
            "/api/projects/invalid_proj/portrait",
            headers={"Authorization": f"Bearer {mock_auth_user['token']}"},
        )

    assert response.status_code == 400
    data = response.get_json()
    assert data["ok"] is False
    assert data["error"]["code"] == "INVALID_REQUEST"


def test_get_project_portrait_internal_error(client, mock_auth_user, mock_group_portrait_service):
    """测试内部错误处理。"""
    mock_group_portrait_service.get_project_portrait.side_effect = RuntimeError("数据库连接失败")

    with patch.object(client.application.config["ctx"], "group_portrait_service", mock_group_portrait_service):
        response = client.get(
            "/api/projects/proj_123/portrait",
            headers={"Authorization": f"Bearer {mock_auth_user['token']}"},
        )

    assert response.status_code == 500
    data = response.get_json()
    assert data["ok"] is False
    assert data["error"]["code"] == "INTERNAL_ERROR"
