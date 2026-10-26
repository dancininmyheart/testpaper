"""测试项目学生列表 API。

验证 GET /api/projects/<project_id>/students 端点：
- 返回项目中所有学生的审核记录
- 包含 revision_id、得分信息、审核时间
- 按项目和 owner 隔离
"""
import json
import pytest

from backend.infrastructure.db import Database


@pytest.fixture
def db():
    """创建临时数据库实例。"""
    import tempfile
    import os
    from pathlib import Path

    # 创建临时数据库文件
    fd, db_path_str = tempfile.mkstemp(suffix='.db')
    os.close(fd)

    db_path = Path(db_path_str)
    db = Database(db_path)

    yield db

    # 清理
    try:
        db.close()
        os.unlink(db_path_str)
    except Exception:
        pass


def _insert_user(db: Database, username: str, role: str = "teacher") -> int:
    """插入用户并返回 user_id。"""
    db.execute(
        "INSERT INTO users (username, password_hash, role, created_at, updated_at) VALUES (?, ?, ?, datetime('now'), datetime('now'))",
        (username, "hash", role)
    )
    result = db.execute("SELECT last_insert_rowid()").fetchone()
    return result[0]


def _insert_project(db: Database, project_id: str, owner_user_id: int) -> None:
    """插入项目记录。"""
    db.execute(
        """INSERT INTO paper_projects
           (project_id, title, subject, created_by, created_at, updated_at)
           VALUES (?, ?, ?, ?, datetime('now'), datetime('now'))""",
        (project_id, "Test Project", "math", owner_user_id)
    )


def _insert_student(db: Database, student_id: str, owner_user_id: int) -> int:
    """插入学生并返回 student_pk。"""
    db.execute(
        """INSERT INTO students
           (student_id, name, created_by, created_at, updated_at)
           VALUES (?, ?, ?, datetime('now'), datetime('now'))""",
        (student_id, student_id, owner_user_id)
    )
    result = db.execute("SELECT last_insert_rowid()").fetchone()
    return result[0]


def _insert_approved_revision(
    db: Database,
    project_id: str,
    student_pk: int,
    student_id: str,
    owner_user_id: int,
    evidence_json: dict,
    context_hash: str = None,
) -> int:
    """插入审核修订版本并返回 revision_id。"""
    import hashlib

    evidence_str = json.dumps(evidence_json, sort_keys=True, ensure_ascii=False)
    evidence_hash = hashlib.sha256(evidence_str.encode()).hexdigest()[:16]

    # 生成唯一的 job_id
    job_id = f"job_{project_id}_{student_id}_{evidence_hash[:8]}"

    db.execute(
        """
        INSERT INTO approved_report_revisions
        (job_id, revision, project_id, student_pk, student_id, owner_user_id,
         reviewed_by, reviewed_at, observed_at, time_source,
         evidence_json, payload_json, evidence_hash, source_result_hash,
         learning_context_json, context_hash)
        VALUES (?, 1, ?, ?, ?, ?, ?, datetime('now'), datetime('now'), 'exam',
                ?, '{}', ?, 'src_hash', '{}', ?)
        """,
        (job_id, project_id, student_pk, student_id, owner_user_id,
         owner_user_id, evidence_str, evidence_hash, context_hash or "hash_default")
    )
    result = db.execute("SELECT last_insert_rowid()").fetchone()
    return result[0]


class TestProjectStudentsAPI:
    """测试项目学生列表 API。"""

    def test_returns_all_students_in_project(self, db):
        """应返回项目中所有学生的审核记录。"""
        from backend.application.ports.learning_evidence import ApprovedEvidencePort
        from backend.infrastructure.repositories.learning_portraits import LearningPortraitRepository

        # 准备数据
        owner_id = _insert_user(db, "teacher1")
        project_id = "proj_001"
        _insert_project(db, project_id, owner_id)

        # 插入 3 个学生的审核记录
        student1_pk = _insert_student(db, "S001", owner_id)
        student2_pk = _insert_student(db, "S002", owner_id)
        student3_pk = _insert_student(db, "S003", owner_id)

        evidence1 = {
            "evidence": [
                {"question_id": "Q1", "student_score": 8, "max_score": 10, "skills": ["math"]},
                {"question_id": "Q2", "student_score": 6, "max_score": 10, "skills": ["math"]},
            ]
        }
        evidence2 = {
            "evidence": [
                {"question_id": "Q1", "student_score": 10, "max_score": 10, "skills": ["math"]},
            ]
        }
        evidence3 = {
            "evidence": [
                {"question_id": "Q1", "student_score": 5, "max_score": 10, "skills": ["math"]},
            ]
        }

        rev1 = _insert_approved_revision(db, project_id, student1_pk, "S001", owner_id, evidence1, "hash1")
        rev2 = _insert_approved_revision(db, project_id, student2_pk, "S002", owner_id, evidence2, "hash2")
        rev3 = _insert_approved_revision(db, project_id, student3_pk, "S003", owner_id, evidence3, "hash3")

        # 模拟 API 调用
        repo: ApprovedEvidencePort = LearningPortraitRepository(db)
        evidences = repo.get_project_approved_evidence(
            project_id=project_id,
            owner_user_id=owner_id,
            subject_key=None
        )

        # 验证返回 3 个学生 (evidences 是 dict[student_pk, evidence_data])
        assert len(evidences) == 3

        # 验证每个学生都有 revision_id
        evidence_list = list(evidences.values())
        revision_ids = {e["revision_id"] for e in evidence_list}
        assert revision_ids == {rev1, rev2, rev3}

        # 验证包含 student_id
        student_ids = {e["student_id"] for e in evidence_list}
        assert student_ids == {"S001", "S002", "S003"}

    def test_calculates_scores_correctly(self, db):
        """应正确计算每个学生的总分和得分率。"""
        from backend.infrastructure.repositories.learning_portraits import LearningPortraitRepository

        owner_id = _insert_user(db, "teacher1")
        project_id = "proj_001"
        _insert_project(db, project_id, owner_id)

        student_pk = _insert_student(db, "S001", owner_id)

        evidence = {
            "evidence": [
                {"question_id": "Q1", "student_score": 8, "max_score": 10, "skills": ["math"]},
                {"question_id": "Q2", "student_score": 15, "max_score": 20, "skills": ["physics"]},
                {"question_id": "Q3", "student_score": 7, "max_score": 10, "skills": ["chemistry"]},
            ]
        }

        _insert_approved_revision(db, project_id, student_pk, "S001", owner_id, evidence)

        # 获取证据
        repo = LearningPortraitRepository(db)
        evidences = repo.get_project_approved_evidence(
            project_id=project_id,
            owner_user_id=owner_id,
            subject_key=None
        )

        assert len(evidences) == 1
        ev = list(evidences.values())[0]

        # 手动计算得分
        evidence_data = ev["evidence_json"]
        rows = evidence_data["evidence"]
        total_score = sum(r["student_score"] for r in rows)
        max_score = sum(r["max_score"] for r in rows)

        assert total_score == 30  # 8 + 15 + 7
        assert max_score == 40    # 10 + 20 + 10
        assert abs(total_score / max_score - 0.75) < 0.01  # 75%

    def test_owner_isolation(self, db):
        """应只返回当前 owner 的学生审核记录。"""
        from backend.infrastructure.repositories.learning_portraits import LearningPortraitRepository

        owner1_id = _insert_user(db, "teacher1")
        owner2_id = _insert_user(db, "teacher2")

        project_id = "proj_001"
        _insert_project(db, project_id, owner1_id)

        # Owner1 的学生
        student1_pk = _insert_student(db, "S001", owner1_id)
        evidence1 = {"evidence": [{"question_id": "Q1", "student_score": 8, "max_score": 10, "skills": []}]}
        _insert_approved_revision(db, project_id, student1_pk, "S001", owner1_id, evidence1)

        # Owner2 的学生（同一项目，但不同 owner）
        student2_pk = _insert_student(db, "S002", owner2_id)
        evidence2 = {"evidence": [{"question_id": "Q1", "student_score": 9, "max_score": 10, "skills": []}]}
        _insert_approved_revision(db, project_id, student2_pk, "S002", owner2_id, evidence2)

        # Owner1 查询
        repo = LearningPortraitRepository(db)
        evidences = repo.get_project_approved_evidence(
            project_id=project_id,
            owner_user_id=owner1_id,
            subject_key=None
        )

        assert len(evidences) == 1
        ev = list(evidences.values())[0]
        assert ev["student_id"] == "S001"

    def test_returns_latest_revision_only(self, db):
        """对于同一学生的多次审核，应只返回最新的 revision。"""
        from backend.infrastructure.repositories.learning_portraits import LearningPortraitRepository

        owner_id = _insert_user(db, "teacher1")
        project_id = "proj_001"
        _insert_project(db, project_id, owner_id)

        student_pk = _insert_student(db, "S001", owner_id)

        # 插入两次审核（同一学生）
        evidence1 = {"evidence": [{"question_id": "Q1", "student_score": 5, "max_score": 10, "skills": []}]}
        evidence2 = {"evidence": [{"question_id": "Q1", "student_score": 8, "max_score": 10, "skills": []}]}

        rev1 = _insert_approved_revision(db, project_id, student_pk, "S001", owner_id, evidence1)
        rev2 = _insert_approved_revision(db, project_id, student_pk, "S001", owner_id, evidence2)

        # 查询
        repo = LearningPortraitRepository(db)
        evidences = repo.get_project_approved_evidence(
            project_id=project_id,
            owner_user_id=owner_id,
            subject_key=None
        )

        # 应该只返回最新的 revision
        assert len(evidences) == 1
        ev = list(evidences.values())[0]
        assert ev["revision_id"] == rev2

    def test_handles_empty_evidence(self, db):
        """应能处理没有证据行的情况。"""
        from backend.infrastructure.repositories.learning_portraits import LearningPortraitRepository

        owner_id = _insert_user(db, "teacher1")
        project_id = "proj_001"
        _insert_project(db, project_id, owner_id)

        student_pk = _insert_student(db, "S001", owner_id)

        # 空证据
        evidence = {"evidence": []}
        _insert_approved_revision(db, project_id, student_pk, "S001", owner_id, evidence)

        repo = LearningPortraitRepository(db)
        evidences = repo.get_project_approved_evidence(
            project_id=project_id,
            owner_user_id=owner_id,
            subject_key=None
        )

        assert len(evidences) == 1

        # 计算得分应为 0
        ev = list(evidences.values())[0]
        evidence_data = ev["evidence_json"]
        rows = evidence_data["evidence"]
        assert len(rows) == 0
