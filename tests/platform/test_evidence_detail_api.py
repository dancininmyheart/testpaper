"""测试审核证据详情 API。

验证：
1. 认证要求
2. Owner 权限验证
3. 证据详情返回（learning_context + evidence_rows）
4. 错误条件（不存在、无权限）
"""
import json

import pytest


def _insert_student(db, student_id_str, name, grade, created_by):
    """辅助函数：插入学生并返回 id。"""
    cursor = db.conn.execute(
        """
        INSERT INTO students (student_id, name, grade, created_by, created_at, updated_at)
        VALUES (?, ?, ?, ?, datetime('now'), datetime('now'))
        RETURNING id
        """,
        (student_id_str, name, grade, created_by)
    )
    result = cursor.fetchone()[0]
    db.conn.commit()
    return result


class TestEvidenceDetailAPI:
    """测试 GET /api/portraits/evidence/<revision_id> 端点。"""

    def test_get_evidence_detail_requires_auth(self, client, app_context):
        """未认证请求应返回 401。"""
        response = client.get("/api/portraits/evidence/1")
        assert response.status_code == 401
        data = response.get_json()
        assert "error" in data

    def test_get_evidence_detail_success(self, client, app_context, auth_headers):
        """成功获取证据详情。"""
        # 准备测试数据：创建一个 approved revision
        db = app_context.db

        # 创建用户并获取用户信息
        username = "test@example.com"
        password = "testpass123"
        app_context.auth_service.ensure_default_user(
            username=username,
            password=password,
            role="teacher"
        )
        _, user, _ = app_context.auth_service.login(username=username, password=password)

        # 创建项目
        project_id = f"proj_{user.id}"
        db.execute(
            """
            INSERT INTO paper_projects (project_id, title, subject, grade, status, created_by, created_at, updated_at)
            VALUES (?, 'Test Project', 'math', 'grade8', 'completed', ?, datetime('now'), datetime('now'))
            """,
            (project_id, user.id)
        )

        # 创建学生
        student_id = _insert_student(
            db,
            f"student_1_{project_id}",
            'Student A',
            'grade8',
            user.id
        )

        # 创建 approved revision with frozen context
        learning_context = {
            "student_pk": student_id,
            "subject_key": "math",
            "skill_namespace": "v1",
            "scoring_manifest": {
                "manifest_hash": "abc123",
                "scale_policy": "rubric",
                "question_count": 5,
                "total_max_score": 50.0
            }
        }

        evidence_json = {
            "evidence": [
                {"question_id": "q1", "student_score": 8, "max_score": 10, "skills": ["algebra"]},
                {"question_id": "q2", "student_score": 6, "max_score": 10, "skills": ["geometry"]}
            ]
        }

        cursor = db.conn.execute(
            """
            INSERT INTO approved_report_revisions
            (job_id, revision, project_id, student_id, reviewed_by, reviewed_at,
             observed_at, time_source, evidence_json, payload_json,
             evidence_hash, source_result_hash,
             student_pk, owner_user_id, learning_context_json, context_hash)
            VALUES (?, 1, ?, ?, ?, datetime('now'), datetime('now'), 'exam',
                    ?, '{}', 'evhash123', 'srchash123',
                    ?, ?, ?, 'hash123')
            """,
            (f"job_{project_id}", project_id, f"student_1_{project_id}", user.id,
             json.dumps(evidence_json), student_id, user.id, json.dumps(learning_context))
        )
        revision_id = cursor.lastrowid

        # 请求证据详情
        response = client.get(
            f"/api/portraits/evidence/{revision_id}",
            headers=auth_headers
        )

        assert response.status_code == 200
        result = response.get_json()
        assert result["ok"] is True
        data = result["data"]

        # 验证响应结构
        assert data["revision_id"] == revision_id
        assert data["student_pk"] == student_id
        assert data["student_id"] == f"student_1_{project_id}"
        assert data["project_id"] == project_id
        assert data["owner_user_id"] == user.id
        assert data["context_hash"] == "hash123"

        # 验证 learning_context
        assert data["learning_context"] is not None
        assert data["learning_context"]["student_pk"] == student_id
        assert data["learning_context"]["subject_key"] == "math"
        assert data["learning_context"]["skill_namespace"] == "v1"

        # 验证 evidence_rows
        assert len(data["evidence_rows"]) == 2
        assert data["evidence_rows"][0]["question_id"] == "q1"
        assert data["evidence_rows"][0]["student_score"] == 8
        assert data["evidence_rows"][1]["question_id"] == "q2"

    def test_get_evidence_detail_not_found(self, client, app_context, auth_headers):
        """不存在的 revision_id 应返回 404。"""
        response = client.get(
            "/api/portraits/evidence/99999",
            headers=auth_headers
        )

        assert response.status_code == 404
        data = response.get_json()
        assert "error" in data

    def test_get_evidence_detail_owner_mismatch(self, client, app_context, auth_headers):
        """访问其他用户的证据应返回 404。"""
        db = app_context.db

        # 创建另一个用户的项目和学生
        other_user_id = 999
        other_project_id = "proj_other"

        # 创建项目
        db.execute(
            """
            INSERT INTO paper_projects (project_id, title, subject, grade, status, created_by, created_at, updated_at)
            VALUES (?, 'Other Project', 'math', 'grade8', 'completed', ?, datetime('now'), datetime('now'))
            """,
            (other_project_id, other_user_id)
        )

        # 创建学生
        student_id = _insert_student(
            db,
            f"student_other_{other_project_id}",
            'Student Other',
            'grade8',
            other_user_id
        )

        # 创建另一个用户的 revision
        cursor = db.conn.execute(
            """
            INSERT INTO approved_report_revisions
            (job_id, revision, project_id, student_id, reviewed_by, reviewed_at,
             observed_at, time_source, evidence_json, payload_json,
             evidence_hash, source_result_hash,
             student_pk, owner_user_id)
            VALUES (?, 1, ?, ?, ?, datetime('now'), datetime('now'), 'exam',
                    '{}', '{}', 'evhash', 'srchash',
                    ?, ?)
            """,
            (f"job_{other_project_id}", other_project_id, f"student_other_{other_project_id}",
             other_user_id, student_id, other_user_id)
        )
        revision_id = cursor.lastrowid

        # 当前用户尝试访问
        response = client.get(
            f"/api/portraits/evidence/{revision_id}",
            headers=auth_headers
        )

        assert response.status_code == 404  # Owner 不匹配返回 404

    def test_get_evidence_detail_handles_missing_context(self, client, app_context, auth_headers):
        """处理缺失 learning_context 的情况。"""
        db = app_context.db

        # 创建用户并获取用户信息
        username = "test@example.com"
        password = "testpass123"
        app_context.auth_service.ensure_default_user(
            username=username,
            password=password,
            role="teacher"
        )
        _, user, _ = app_context.auth_service.login(username=username, password=password)

        # 创建项目
        project_id = f"proj_{user.id}"
        db.execute(
            """
            INSERT INTO paper_projects (project_id, title, subject, grade, status, created_by, created_at, updated_at)
            VALUES (?, 'Test Project', 'math', 'grade8', 'completed', ?, datetime('now'), datetime('now'))
            """,
            (project_id, user.id)
        )

        # 创建学生
        student_id = _insert_student(
            db,
            f"student_legacy_{project_id}",
            'Student Legacy',
            'grade8',
            user.id
        )

        # 创建没有 learning_context 的 revision（legacy 数据）
        cursor = db.conn.execute(
            """
            INSERT INTO approved_report_revisions
            (job_id, revision, project_id, student_id, reviewed_by, reviewed_at,
             observed_at, time_source, evidence_json, payload_json,
             evidence_hash, source_result_hash,
             student_pk, owner_user_id)
            VALUES (?, 1, ?, ?, ?, datetime('now'), datetime('now'), 'exam',
                    '{"evidence": []}', '{}', 'evhash', 'srchash',
                    ?, ?)
            """,
            (f"job_{project_id}_legacy", project_id, f"student_legacy_{project_id}",
             user.id, student_id, user.id)
        )
        revision_id = cursor.lastrowid

        response = client.get(
            f"/api/portraits/evidence/{revision_id}",
            headers=auth_headers
        )

        assert response.status_code == 200
        result = response.get_json()
        assert result["ok"] is True
        data = result["data"]
        assert data["learning_context"] is None  # 缺失时为 None
        assert data["evidence_rows"] == []  # 空数组

    def test_get_evidence_detail_handles_invalid_json(self, client, app_context, auth_headers):
        """处理无效 JSON 的情况。"""
        db = app_context.db

        # 创建用户并获取用户信息
        username = "test@example.com"
        password = "testpass123"
        app_context.auth_service.ensure_default_user(
            username=username,
            password=password,
            role="teacher"
        )
        _, user, _ = app_context.auth_service.login(username=username, password=password)

        # 创建项目
        project_id = f"proj_{user.id}"
        db.execute(
            """
            INSERT INTO paper_projects (project_id, title, subject, grade, status, created_by, created_at, updated_at)
            VALUES (?, 'Test Project', 'math', 'grade8', 'completed', ?, datetime('now'), datetime('now'))
            """,
            (project_id, user.id)
        )

        # 创建学生
        student_id = _insert_student(
            db,
            f"student_invalid_{project_id}",
            'Student Invalid',
            'grade8',
            user.id
        )

        # 创建包含无效 JSON 的 revision
        cursor = db.conn.execute(
            """
            INSERT INTO approved_report_revisions
            (job_id, revision, project_id, student_id, reviewed_by, reviewed_at,
             observed_at, time_source, evidence_json, payload_json,
             evidence_hash, source_result_hash,
             student_pk, owner_user_id, learning_context_json)
            VALUES (?, 1, ?, ?, ?, datetime('now'), datetime('now'), 'exam',
                    'invalid json', '{}', 'evhash', 'srchash',
                    ?, ?, 'also invalid')
            """,
            (f"job_{project_id}_invalid", project_id, f"student_invalid_{project_id}",
             user.id, student_id, user.id)
        )
        revision_id = cursor.lastrowid

        response = client.get(
            f"/api/portraits/evidence/{revision_id}",
            headers=auth_headers
        )

        assert response.status_code == 200
        result = response.get_json()
        assert result["ok"] is True
        data = result["data"]
        # JSON 解析失败应返回 None/空数组，不应崩溃
        assert data["learning_context"] is None
        assert data["evidence_rows"] == []

    def test_get_evidence_detail_json_structure(self, client, app_context, auth_headers):
        """验证响应 JSON 结构完整性。"""
        db = app_context.db

        # 创建用户并获取用户信息
        username = "test@example.com"
        password = "testpass123"
        app_context.auth_service.ensure_default_user(
            username=username,
            password=password,
            role="teacher"
        )
        _, user, _ = app_context.auth_service.login(username=username, password=password)

        # 创建项目
        project_id = f"proj_{user.id}"
        db.execute(
            """
            INSERT INTO paper_projects (project_id, title, subject, grade, status, created_by, created_at, updated_at)
            VALUES (?, 'Test Project', 'math', 'grade8', 'completed', ?, datetime('now'), datetime('now'))
            """,
            (project_id, user.id)
        )

        # 创建学生
        student_id = _insert_student(
            db,
            f"student_struct_{project_id}",
            'Student Structure',
            'grade8',
            user.id
        )

        # 创建完整的 revision
        learning_context = {
            "student_pk": student_id,
            "subject_key": "math",
            "skill_namespace": "v1",
            "scoring_manifest": {"manifest_hash": "abc"}
        }

        cursor = db.conn.execute(
            """
            INSERT INTO approved_report_revisions
            (job_id, revision, project_id, student_id, reviewed_by, reviewed_at,
             observed_at, time_source, evidence_json, payload_json,
             evidence_hash, source_result_hash,
             student_pk, owner_user_id, learning_context_json, context_hash)
            VALUES (?, 1, ?, ?, ?, datetime('now'), datetime('now'), 'exam',
                    '{"evidence": []}', '{}', 'evhash', 'srchash',
                    ?, ?, ?, 'hash')
            """,
            (f"job_{project_id}_struct", project_id, f"student_struct_{project_id}",
             user.id, student_id, user.id, json.dumps(learning_context))
        )
        revision_id = cursor.lastrowid

        response = client.get(
            f"/api/portraits/evidence/{revision_id}",
            headers=auth_headers
        )

        assert response.status_code == 200
        result = response.get_json()
        assert result["ok"] is True
        data = result["data"]

        # 验证所有必需字段存在
        required_fields = [
            "revision_id", "student_pk", "student_id", "project_id", "owner_user_id",
            "learning_context", "context_hash", "evidence_rows"
        ]
        for field in required_fields:
            assert field in data, f"Missing field: {field}"
