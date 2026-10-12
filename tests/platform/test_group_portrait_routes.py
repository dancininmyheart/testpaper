"""测试群体画像 API 路由。

验证：
1. GET /projects/<project_id>/portrait - 获取项目群体画像
2. GET /projects/<project_id>/students - 获取项目学生列表
3. GET /portraits/evidence/<revision_id> - 获取证据详情
4. 认证和授权检查
"""
import json
import os
import tempfile
from pathlib import Path

import pytest

from backend.infrastructure.db import Database
from backend.main import create_app


@pytest.fixture
def temp_db_path():
    """创建临时数据库路径。"""
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    yield Path(path)
    # 清理
    try:
        os.unlink(path)
    except Exception:
        pass


@pytest.fixture
def temp_db(temp_db_path):
    """创建临时测试数据库。"""
    db = Database(temp_db_path)
    yield db
    # 关闭数据库连接
    db.close()


@pytest.fixture
def app(temp_db, temp_db_path, monkeypatch):
    """创建 Flask 测试应用。"""
    # 设置环境变量使用临时数据库
    monkeypatch.setenv("DATABASE_PATH", str(temp_db_path))
    monkeypatch.setenv("SECRET_KEY", "test_secret_key")

    app = create_app(start_worker=False)
    app.config["TESTING"] = True

    # 关键：替换 app context 中的 db 为测试的 temp_db
    # 这样所有通过 ctx 访问的服务都会使用同一个数据库实例
    ctx = app.config["ctx"]
    ctx.db = temp_db

    # 重新初始化依赖 db 的服务
    from backend.infrastructure.repositories.learning_portraits import LearningPortraitRepository
    from backend.application.group_portrait_service import GroupPortraitService

    ctx.learning_portrait_repo = LearningPortraitRepository(temp_db)
    ctx.evidence_port = ctx.learning_portrait_repo  # 关键：evidence_port 也指向同一个 repo
    ctx.group_portrait_service = GroupPortraitService(ctx.learning_portrait_repo)

    yield app

    # 清理 app context
    if hasattr(app.config, "ctx"):
        ctx = app.config["ctx"]
        if hasattr(ctx, "close"):
            ctx.close()


@pytest.fixture
def client(app):
    """创建 Flask 测试客户端。"""
    return app.test_client()


@pytest.fixture
def auth_headers(app, client):
    """创建认证头。"""
    ctx = client.application.config["ctx"]

    # 使用 auth_service 创建用户并登录
    username = "test@example.com"
    password = "testpass123"

    ctx.auth_service.ensure_default_user(
        username=username,
        password=password,
        role="teacher"
    )
    token, user, _ = ctx.auth_service.login(
        username=username,
        password=password
    )

    return {"Authorization": f"Bearer {token}"}, user.id


def _insert_user(db, username):
    """插入测试用户。"""
    cursor = db.execute(
        """
        INSERT INTO users (username, password_hash, role, created_at, updated_at)
        VALUES (?, 'hash', 'teacher', datetime('now'), datetime('now'))
        """,
        (username,),
    )
    return cursor.lastrowid


def _insert_project(db, owner_user_id, title):
    """插入测试项目。"""
    import uuid
    project_id = f"proj_{uuid.uuid4().hex[:12]}"
    db.execute(
        """
        INSERT INTO paper_projects (project_id, title, subject, grade, status, created_by, created_at, updated_at)
        VALUES (?, ?, 'math', 'grade9', 'ready', ?, datetime('now'), datetime('now'))
        """,
        (project_id, title, owner_user_id),
    )
    return project_id


def _insert_student(db, project_id, student_id, created_by):
    """插入测试学生。"""
    cursor = db.execute(
        """
        INSERT INTO students (student_id, name, grade, created_by, created_at, updated_at)
        VALUES (?, ?, 'grade9', ?, datetime('now'), datetime('now'))
        """,
        (student_id, student_id, created_by),
    )
    return cursor.lastrowid


def _insert_approved_revision(db, project_id, student_pk, owner_user_id, evidence_json, context_json=None):
    """插入审核通过的报告修订。"""
    import hashlib
    from datetime import datetime, timezone

    # 注意：实际表使用 student_id (TEXT) 而不是 student_pk
    # student_pk 是 students 表的自增 id，我们需要查询对应的 student_id
    student_id_row = db.execute("SELECT student_id FROM students WHERE id = ?", (student_pk,)).fetchone()
    if not student_id_row:
        raise ValueError(f"Student with pk {student_pk} not found")
    student_id = student_id_row[0]

    job_id = f"job_{project_id}_{student_id}"
    evidence_str = json.dumps(evidence_json, sort_keys=True)
    evidence_hash = hashlib.sha256(evidence_str.encode()).hexdigest()[:16]

    # 构建完整的 learning_context（符合 LearningContext.to_dict() 格式）
    context_hash = None
    context_str = None
    if context_json:
        now_iso = datetime.now(timezone.utc).isoformat()

        # 计算 manifest_hash（从 answer_trace 或 evidence 中提取问题）
        questions = []
        if "answer_trace" in evidence_json:
            questions = evidence_json.get("answer_trace", [])
        elif "evidence" in evidence_json:
            questions = evidence_json.get("evidence", [])
        else:
            questions = evidence_json.get("questions", [])

        manifest_items = []
        for q in questions:
            qid = q.get("question_id", "")
            max_score = q.get("max_score", 0.0)
            manifest_items.append(f"{qid}:{max_score}")
        manifest_str = "|".join(sorted(manifest_items))
        manifest_hash = hashlib.sha256(manifest_str.encode()).hexdigest()

        full_context = {
            "student_pk": student_pk,
            "subject_key": context_json.get("subject_key"),
            "skill_namespace": context_json.get("skill_namespace"),
            "scoring_manifest": {
                "manifest_hash": manifest_hash,
                "scale_policy": context_json.get("scoring_manifest", {}).get("scale_policy", "rubric"),
                "question_count": len(questions),
                "total_max_score": sum(q.get("max_score", 0.0) for q in questions),
            },
            "observed_at": now_iso,
            "observed_at_precision": "minute",
        }

        context_str = json.dumps(full_context, sort_keys=True)
        context_hash = hashlib.sha256(context_str.encode()).hexdigest()

    cursor = db.execute(
        """
        INSERT INTO approved_report_revisions (
            job_id, revision, project_id, student_id, student_pk, reviewed_by, owner_user_id,
            reviewed_at, observed_at, time_source,
            evidence_json, payload_json, evidence_hash, source_result_hash,
            learning_context_json, context_hash
        ) VALUES (?, 1, ?, ?, ?, ?, ?, datetime('now'), datetime('now'), 'manual', ?, '{}', ?, 'hash123', ?, ?)
        """,
        (
            job_id,
            project_id,
            student_id,
            student_pk,
            owner_user_id,
            owner_user_id,
            evidence_str,
            evidence_hash,
            context_str,
            context_hash,
        ),
    )
    return cursor.lastrowid


class TestGroupPortraitAPI:
    """测试群体画像 API 端点。"""

    def test_get_project_portrait_success(self, client, temp_db, auth_headers):
        """测试获取项目群体画像 - 成功场景。"""
        headers, user_id = auth_headers

        # 创建项目和学生
        project_id = _insert_project(temp_db, user_id, "Test Project")
        student1_pk = _insert_student(temp_db, project_id, "student1", user_id)
        student2_pk = _insert_student(temp_db, project_id, "student2", user_id)

        # 创建审核证据 - 使用 answer_trace 格式
        evidence1 = {
            "answer_trace": [
                {
                    "question_id": "q1",
                    "skill_tags": ["algebra"],
                    "score": 8.0,
                    "max_score": 10.0,
                }
            ]
        }
        evidence2 = {
            "answer_trace": [
                {
                    "question_id": "q1",
                    "skill_tags": ["algebra"],
                    "score": 6.0,
                    "max_score": 10.0,
                }
            ]
        }

        context = {
            "subject_key": "math",
            "skill_namespace": "v1",
            "scoring_manifest": {"scale_policy": "rubric"},
        }

        _insert_approved_revision(temp_db, project_id, student1_pk, user_id, evidence1, context)
        _insert_approved_revision(temp_db, project_id, student2_pk, user_id, evidence2, context)

        # 发送请求
        response = client.get(f"/api/projects/{project_id}/portrait", headers=headers)

        # 验证响应
        assert response.status_code == 200
        result = response.get_json()
        assert result is not None, f"Response JSON is None. Raw data: {response.data}"
        assert result["ok"] is True

        data = result["data"]
        assert data["project_id"] == project_id
        assert len(data["skill_metrics"]) == 1
        assert data["skill_metrics"][0]["skill_id"] == "algebra"
        # 学生等权: (0.8 + 0.6) / 2 = 0.7
        assert abs(data["skill_metrics"][0]["mean_value"] - 0.7) < 0.01
        assert data["coverage"]["reviewed_student_count"] == 2

    def test_get_project_portrait_unauthorized(self, client, temp_db):
        """测试未认证访问群体画像。"""
        response = client.get("/api/projects/1/portrait")
        assert response.status_code == 401

    def test_get_project_portrait_empty(self, client, temp_db, auth_headers):
        """测试空项目的群体画像。"""
        headers, user_id = auth_headers
        project_id = _insert_project(temp_db, user_id, "Empty Project")

        response = client.get(f"/api/projects/{project_id}/portrait", headers=headers)

        assert response.status_code == 200
        result = response.get_json()
        assert result["ok"] is True
        data = result["data"]
        assert data["project_id"] == project_id
        assert len(data["skill_metrics"]) == 0
        assert data["coverage"]["reviewed_student_count"] == 0


class TestProjectStudentsAPI:
    """测试项目学生列表 API。"""

    def test_get_project_students_success(self, app, client, temp_db, auth_headers):
        """测试获取项目学生列表 - 成功场景。"""
        headers, user_id = auth_headers

        # 创建项目和学生
        project_id = _insert_project(temp_db, user_id, "Test Project")
        student1_pk = _insert_student(temp_db, project_id, "student1", user_id)
        student2_pk = _insert_student(temp_db, project_id, "student2", user_id)

        # 创建审核证据 - 使用 answer_trace 格式
        evidence1 = {
            "answer_trace": [
                {
                    "question_id": "q1",
                    "score": 80.0,
                    "max_score": 100.0,
                }
            ]
        }
        evidence2 = {
            "answer_trace": [
                {
                    "question_id": "q1",
                    "score": 60.0,
                    "max_score": 100.0,
                }
            ]
        }

        context = {
            "subject_key": "math",
            "skill_namespace": "v1",
            "scoring_manifest": {"scale_policy": "rubric"},
        }

        rev1_id = _insert_approved_revision(temp_db, project_id, student1_pk, user_id, evidence1, context)
        rev2_id = _insert_approved_revision(temp_db, project_id, student2_pk, user_id, evidence2, context)

        # 发送请求
        response = client.get(f"/api/projects/{project_id}/students", headers=headers)

        # 验证响应
        assert response.status_code == 200
        result = response.get_json()
        assert result is not None, f"Response is None. Raw: {response.data}"

        # _json_response 返回 {"ok": true, "data": {...}} 格式
        assert result.get("ok") is True
        data = result["data"]
        assert data["project_id"] == project_id
        assert data["total_count"] == 2
        assert len(data["students"]) == 2

        # 验证学生数据
        students_by_id = {s["student_id"]: s for s in data["students"]}
        assert students_by_id["student1"]["total_score"] == 80.0
        assert students_by_id["student1"]["max_score"] == 100.0
        assert students_by_id["student1"]["score_rate"] == 80.0
        assert students_by_id["student2"]["score_rate"] == 60.0

    def test_get_project_students_unauthorized(self, app, client):
        """测试未认证访问学生列表。"""
        response = client.get("/api/projects/1/students")
        assert response.status_code == 401

    def test_get_project_students_empty(self, app, client, temp_db, auth_headers):
        """测试空项目的学生列表。"""
        headers, user_id = auth_headers
        project_id = _insert_project(temp_db, user_id, "Empty Project")

        response = client.get(f"/api/projects/{project_id}/students", headers=headers)

        assert response.status_code == 200
        result = response.get_json()
        assert result["ok"] is True
        data = result["data"]
        assert data["total_count"] == 0
        assert len(data["students"]) == 0


class TestEvidenceDetailAPI:
    """测试证据详情 API。"""

    def test_get_evidence_detail_success(self, app, client, temp_db, auth_headers):
        """测试获取证据详情 - 成功场景。"""
        headers, user_id = auth_headers

        # 创建项目和学生
        project_id = _insert_project(temp_db, user_id, "Test Project")
        student_pk = _insert_student(temp_db, project_id, "student1", user_id)

        # 创建审核证据 - 使用 evidence 格式（证据详情页使用的格式）
        evidence = {
            "evidence": [
                {
                    "question_id": "q1",
                    "skills": ["algebra", "geometry"],
                    "student_score": 8.0,
                    "max_score": 10.0,
                    "student_answer": "x = 5",
                    "correct_answer": "x = 5",
                    "judgement": "正确",
                }
            ]
        }

        context = {
            "subject_key": "math",
            "skill_namespace": "v1",
            "scoring_manifest": {"scale_policy": "rubric"},
        }

        revision_id = _insert_approved_revision(temp_db, project_id, student_pk, user_id, evidence, context)

        # 发送请求
        response = client.get(f"/api/portraits/evidence/{revision_id}", headers=headers)

        # 验证响应
        assert response.status_code == 200
        result = response.get_json()
        assert result["ok"] is True
        data = result["data"]
        assert data["revision_id"] == revision_id
        assert data["student_id"] == "student1"
        assert data["student_pk"] == student_pk
        assert data["project_id"] == project_id
        assert data["owner_user_id"] == user_id
        assert len(data["evidence_rows"]) == 1

        # 验证证据行
        row = data["evidence_rows"][0]
        assert row["question_id"] == "q1"
        assert row["student_score"] == 8.0
        assert row["max_score"] == 10.0
        assert row["skills"] == ["algebra", "geometry"]
        assert row["student_answer"] == "x = 5"
        assert row["correct_answer"] == "x = 5"
        assert row["judgement"] == "正确"

        # 验证上下文
        assert data["learning_context"] is not None
        assert data["learning_context"]["subject_key"] == "math"

    def test_get_evidence_detail_unauthorized(self, app, client):
        """测试未认证访问证据详情。"""
        response = client.get("/api/portraits/evidence/1")
        assert response.status_code == 401

    def test_get_evidence_detail_not_found(self, app, client, auth_headers):
        """测试访问不存在的证据。"""
        headers, _ = auth_headers

        response = client.get("/api/portraits/evidence/99999", headers=headers)

        assert response.status_code == 404

    def test_get_evidence_detail_owner_isolation(self, app, client, temp_db, auth_headers):
        """测试 owner 隔离 - 不能访问其他用户的证据。"""
        headers, user_id = auth_headers

        # 创建另一个用户的项目和证据
        other_user_id = _insert_user(temp_db, "other_user")
        project_id = _insert_project(temp_db, other_user_id, "Other Project")
        student_pk = _insert_student(temp_db, project_id, "student1", other_user_id)

        evidence = {
            "evidence": [
                {
                    "question_id": "q1",
                    "student_score": 5.0,
                    "max_score": 10.0
                }
            ]
        }
        revision_id = _insert_approved_revision(temp_db, project_id, student_pk, other_user_id, evidence)

        # 尝试访问
        response = client.get(f"/api/portraits/evidence/{revision_id}", headers=headers)

        # 应该返回 404（不暴露是否存在）
        assert response.status_code == 404
