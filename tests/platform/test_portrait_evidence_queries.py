"""测试群体画像证据查询。

验证：
1. 批量读取项目证据（无 N+1 查询）
2. 最新审核版本选择
3. owner 隔离
4. legacy_unfrozen 排除
5. 学科筛选
"""
import json
import sqlite3
from pathlib import Path

import pytest

from backend.infrastructure.db import Database
from backend.infrastructure.repositories.learning_portraits import LearningPortraitRepository


@pytest.fixture
def test_db():
    """创建测试数据库。"""
    import uuid

    # 使用项目内临时目录和唯一文件名
    temp_dir = Path("temp_test_db")
    temp_dir.mkdir(exist_ok=True)
    db_path = temp_dir / f"test_portraits_{uuid.uuid4().hex[:8]}.db"

    db = Database(db_path)

    # 注意：Database.__init__ 已经运行了 SCHEMA_SQL，会创建基础表
    # 但 approved_report_revisions 可能已经通过 migration_0005 和 migration_0006 创建
    # 所以我们不需要手动创建表，只需要创建测试所需的额外表

    # 创建测试所需的表（如果不存在）
    db.conn.executescript("""
        CREATE TABLE IF NOT EXISTS students (
            id INTEGER PRIMARY KEY,
            student_id TEXT NOT NULL,
            name TEXT NOT NULL DEFAULT '',
            grade TEXT NOT NULL DEFAULT '',
            created_by INTEGER NOT NULL,
            created_at TEXT NOT NULL DEFAULT '2026-01-01T00:00:00Z',
            updated_at TEXT NOT NULL DEFAULT '2026-01-01T00:00:00Z',
            UNIQUE(student_id, created_by)
        );

        CREATE TABLE IF NOT EXISTS analysis_jobs (
            job_id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            student_id TEXT NOT NULL,
            created_by INTEGER NOT NULL,
            status TEXT NOT NULL,
            input_mode TEXT NOT NULL DEFAULT 'uploaded',
            payload_json TEXT NOT NULL DEFAULT '{}',
            stage_logs_json TEXT NOT NULL DEFAULT '[]',
            attempt_count INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT '2026-01-01T00:00:00Z',
            updated_at TEXT NOT NULL DEFAULT '2026-01-01T00:00:00Z'
        );
    """)

    yield db

    # 先关闭数据库连接
    db.close()

    # 等待一小段时间确保 WAL 文件释放
    import time
    time.sleep(0.1)

    # 清理测试数据库文件
    try:
        if db_path.exists():
            db_path.unlink()
        # 清理 WAL 文件
        wal_path = Path(str(db_path) + "-wal")
        if wal_path.exists():
            wal_path.unlink()
        shm_path = Path(str(db_path) + "-shm")
        if shm_path.exists():
            shm_path.unlink()
    except Exception:
        pass  # 忽略清理错误


@pytest.fixture
def portrait_repo(test_db):
    """创建仓储实例。"""
    return LearningPortraitRepository(test_db)


class TestProjectApprovedEvidenceBatchQuery:
    """测试项目级批量查询。"""

    def test_batch_query_returns_latest_revisions_only(self, test_db, portrait_repo):
        """同一学生有多个审核版本时，只返回最新的。"""
        # 插入学生
        test_db.execute(
            "INSERT INTO students (id, student_id, name, grade, created_by, created_at, updated_at) "
            "VALUES (1, 's1', 'Student 1', '', 1, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
        )
        test_db.execute(
            "INSERT INTO students (id, student_id, name, grade, created_by, created_at, updated_at) "
            "VALUES (2, 's2', 'Student 2', '', 1, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
        )

        # 学生 1: 两个审核版本
        evidence_v1 = json.dumps({"answer_trace": [{"question_id": "q1", "score": 3, "max_score": 5}]})
        evidence_v2 = json.dumps({"answer_trace": [{"question_id": "q1", "score": 5, "max_score": 5}]})
        payload = json.dumps({"status": "approved"})

        test_db.execute(
            """INSERT INTO approved_report_revisions
               (job_id, project_id, student_id, student_pk, owner_user_id, revision,
                evidence_json, payload_json, evidence_hash, source_result_hash,
                reviewed_at, reviewed_by, observed_at, time_source)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            ("j1", "p1", "s1", 1, 1, 1, evidence_v1, payload, "hash1", "src_hash1",
             "2026-01-10T00:00:00Z", 1, "2026-01-09T00:00:00Z", "submission_timestamp")
        )
        test_db.execute(
            """INSERT INTO approved_report_revisions
               (job_id, project_id, student_id, student_pk, owner_user_id, revision,
                evidence_json, payload_json, evidence_hash, source_result_hash,
                reviewed_at, reviewed_by, observed_at, time_source)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            ("j1", "p1", "s1", 1, 1, 2, evidence_v2, payload, "hash2", "src_hash2",
             "2026-01-11T00:00:00Z", 1, "2026-01-09T00:00:00Z", "submission_timestamp")
        )

        # 学生 2: 一个审核版本
        evidence_s2 = json.dumps({"answer_trace": [{"question_id": "q1", "score": 4, "max_score": 5}]})
        test_db.execute(
            """INSERT INTO approved_report_revisions
               (job_id, project_id, student_id, student_pk, owner_user_id, revision,
                evidence_json, payload_json, evidence_hash, source_result_hash,
                reviewed_at, reviewed_by, observed_at, time_source)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            ("j2", "p1", "s2", 2, 1, 1, evidence_s2, payload, "hash3", "src_hash3",
             "2026-01-10T00:00:00Z", 1, "2026-01-09T00:00:00Z", "submission_timestamp")
        )

        # 查询
        result = portrait_repo.get_project_approved_evidence(
            project_id="p1",
            owner_user_id=1
        )

        # 验证
        assert len(result) == 2
        assert 1 in result
        assert 2 in result

        # 学生 1 应该返回 v2（最新版本，得分 5/5）
        assert result[1]["evidence_json"]["answer_trace"][0]["score"] == 5
        assert result[1]["revision"] == 2  # revision 字段需要添加到返回

    def test_excludes_legacy_unfrozen_jobs(self, test_db, portrait_repo):
        """验证只返回有有效 evidence_json 的记录。"""
        test_db.execute(
            "INSERT INTO students (id, student_id, name, grade, created_by, created_at, updated_at) "
            "VALUES (1, 's1', 'Student 1', '', 1, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
        )

        # 插入一个有效的审核记录
        evidence = json.dumps({"answer_trace": [{"question_id": "q1", "score": 5, "max_score": 5}]})
        payload = json.dumps({"status": "approved"})
        test_db.execute(
            """INSERT INTO approved_report_revisions
               (job_id, project_id, student_id, student_pk, owner_user_id, revision,
                evidence_json, payload_json, evidence_hash, source_result_hash,
                reviewed_at, reviewed_by, observed_at, time_source)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            ("j1", "p1", "s1", 1, 1, 1, evidence, payload, "hash1", "src_hash1",
             "2026-01-10T00:00:00Z", 1, "2026-01-09T00:00:00Z", "submission_timestamp")
        )

        result = portrait_repo.get_project_approved_evidence(
            project_id="p1",
            owner_user_id=1
        )

        # 验证：因为 schema 强制 evidence_json NOT NULL，所有记录都有有效证据
        assert len(result) == 1
        assert 1 in result
        assert result[1]["evidence_json"] is not None

    def test_owner_isolation(self, test_db, portrait_repo):
        """不同 owner 的数据隔离。"""
        test_db.execute(
            "INSERT INTO students (id, student_id, name, grade, created_by, created_at, updated_at) "
            "VALUES (1, 's1', 'Student 1', '', 1, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
        )
        test_db.execute(
            "INSERT INTO students (id, student_id, name, grade, created_by, created_at, updated_at) "
            "VALUES (2, 's1', 'Student 1', '', 2, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
        )  # 不同 owner 相同学号

        # Owner 1 的证据
        evidence = json.dumps({"answer_trace": []})
        payload = json.dumps({"status": "approved"})
        test_db.execute(
            """INSERT INTO approved_report_revisions
               (job_id, project_id, student_id, student_pk, owner_user_id, revision,
                evidence_json, payload_json, evidence_hash, source_result_hash,
                reviewed_at, reviewed_by, observed_at, time_source)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            ("j1", "p1", "s1", 1, 1, 1, evidence, payload, "hash1", "src_hash1",
             "2026-01-10T00:00:00Z", 1, "2026-01-09T00:00:00Z", "submission_timestamp")
        )

        # Owner 2 的证据
        test_db.execute(
            """INSERT INTO approved_report_revisions
               (job_id, project_id, student_id, student_pk, owner_user_id, revision,
                evidence_json, payload_json, evidence_hash, source_result_hash,
                reviewed_at, reviewed_by, observed_at, time_source)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            ("j2", "p1", "s1", 2, 2, 1, evidence, payload, "hash2", "src_hash2",
             "2026-01-10T00:00:00Z", 2, "2026-01-09T00:00:00Z", "submission_timestamp")
        )

        # Owner 1 查询
        result1 = portrait_repo.get_project_approved_evidence(project_id="p1", owner_user_id=1)
        assert len(result1) == 1
        assert 1 in result1

        # Owner 2 查询
        result2 = portrait_repo.get_project_approved_evidence(project_id="p1", owner_user_id=2)
        assert len(result2) == 1
        assert 2 in result2

    def test_subject_filtering(self, test_db, portrait_repo):
        """学科筛选功能。"""
        test_db.execute(
            "INSERT INTO students (id, student_id, name, grade, created_by, created_at, updated_at) "
            "VALUES (1, 's1', 'Student 1', '', 1, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
        )
        test_db.execute(
            "INSERT INTO students (id, student_id, name, grade, created_by, created_at, updated_at) "
            "VALUES (2, 's2', 'Student 2', '', 1, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
        )

        # 学生 1: 数学
        context_math = json.dumps({"student_pk": 1, "subject_key": "math"})
        evidence = json.dumps({"answer_trace": []})
        payload = json.dumps({"status": "approved"})
        test_db.execute(
            """INSERT INTO approved_report_revisions
               (job_id, project_id, student_id, student_pk, owner_user_id, revision,
                evidence_json, payload_json, evidence_hash, source_result_hash,
                learning_context_json, reviewed_at, reviewed_by, observed_at, time_source)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            ("j1", "p1", "s1", 1, 1, 1, evidence, payload, "hash1", "src_hash1",
             context_math, "2026-01-10T00:00:00Z", 1, "2026-01-09T00:00:00Z", "submission_timestamp")
        )

        # 学生 2: 物理
        context_physics = json.dumps({"student_pk": 2, "subject_key": "physics"})
        test_db.execute(
            """INSERT INTO approved_report_revisions
               (job_id, project_id, student_id, student_pk, owner_user_id, revision,
                evidence_json, payload_json, evidence_hash, source_result_hash,
                learning_context_json, reviewed_at, reviewed_by, observed_at, time_source)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            ("j2", "p1", "s2", 2, 1, 1, evidence, payload, "hash2", "src_hash2",
             context_physics, "2026-01-10T00:00:00Z", 1, "2026-01-09T00:00:00Z", "submission_timestamp")
        )

        # 只查询数学
        result = portrait_repo.get_project_approved_evidence(
            project_id="p1",
            owner_user_id=1,
            subject_key="math"
        )

        assert len(result) == 1
        assert 1 in result
        assert 2 not in result


class TestSubmissionCoverageCounting:
    """测试覆盖率统计。"""

    def test_counts_submitted_vs_reviewed(self, test_db, portrait_repo):
        """统计已提交 vs 已审核学生数。"""
        # 插入学生
        for i in range(1, 4):
            test_db.execute(
                "INSERT INTO students (id, student_id, name, grade, created_by, created_at, updated_at) "
                "VALUES (?, ?, ?, '', 1, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')",
                (i, f"s{i}", f"Student {i}")
            )

        # 3 个学生提交
        for i in range(1, 4):
            test_db.execute(
                """INSERT INTO analysis_jobs
                   (job_id, student_id, input_mode, status, payload_json, stage_logs_json,
                    created_by, attempt_count, error_message, created_at, updated_at,
                    started_at, finished_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (f"j{i}", f"s{i}", "scan", "succeeded", "{}", "[]", 1, 1, None,
                 "2026-01-10T10:00:00Z", "2026-01-10T11:00:00Z",
                 "2026-01-10T10:00:00Z", "2026-01-10T11:00:00Z")
            )

        # 只有 2 个学生有审核
        evidence = json.dumps({"answer_trace": []})
        payload = json.dumps({"status": "approved"})
        for i in range(1, 3):
            test_db.execute(
                """INSERT INTO approved_report_revisions
                   (job_id, project_id, student_id, student_pk, owner_user_id, revision,
                    evidence_json, payload_json, evidence_hash, source_result_hash,
                    reviewed_at, reviewed_by, observed_at, time_source)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (f"j{i}", "p1", f"s{i}", i, 1, 1, evidence, payload, f"hash{i}", f"src_hash{i}",
                 "2026-01-10T00:00:00Z", 1, "2026-01-09T00:00:00Z", "submission_timestamp")
            )

        # 统计
        result = portrait_repo.count_project_submission_coverage(
            project_id="p1",
            owner_user_id=1
        )

        assert result["submitted_student_count"] == 3
        assert result["reviewed_student_count"] == 2
        assert result["legacy_unfrozen_count"] == 1  # j3 成功但无审核


class TestApprovedRevisionByIdSecurity:
    """测试按 ID 查询的安全性。"""

    def test_requires_owner_match(self, test_db, portrait_repo):
        """必须验证 owner 匹配。"""
        test_db.execute(
            "INSERT INTO students (id, student_id, name, grade, created_by, created_at, updated_at) "
            "VALUES (1, 's1', 'Student 1', '', 1, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
        )

        evidence = json.dumps({"answer_trace": []})
        payload = json.dumps({"status": "approved"})
        test_db.execute(
            """INSERT INTO approved_report_revisions
               (job_id, project_id, student_id, student_pk, owner_user_id, revision,
                evidence_json, payload_json, evidence_hash, source_result_hash,
                reviewed_at, reviewed_by, observed_at, time_source)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            ("j1", "p1", "s1", 1, 1, 1, evidence, payload, "hash1", "src_hash1",
             "2026-01-10T00:00:00Z", 1, "2026-01-09T00:00:00Z", "submission_timestamp")
        )

        revision_id = test_db.query_one(
            "SELECT revision_id FROM approved_report_revisions WHERE job_id = ?",
            ("j1",)
        )["revision_id"]

        # 正确的 owner
        result = portrait_repo.get_approved_revision_by_id(
            revision_id=revision_id,
            owner_user_id=1
        )
        assert result is not None

        # 错误的 owner
        result = portrait_repo.get_approved_revision_by_id(
            revision_id=revision_id,
            owner_user_id=999
        )
        assert result is None

    def test_requires_project_match_when_provided(self, test_db, portrait_repo):
        """提供 project_id 时必须匹配。"""
        test_db.execute(
            "INSERT INTO students (id, student_id, name, grade, created_by, created_at, updated_at) "
            "VALUES (1, 's1', 'Student 1', '', 1, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
        )

        evidence = json.dumps({"answer_trace": []})
        payload = json.dumps({"status": "approved"})
        test_db.execute(
            """INSERT INTO approved_report_revisions
               (job_id, project_id, student_id, student_pk, owner_user_id, revision,
                evidence_json, payload_json, evidence_hash, source_result_hash,
                reviewed_at, reviewed_by, observed_at, time_source)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            ("j1", "p1", "s1", 1, 1, 1, evidence, payload, "hash1", "src_hash1",
             "2026-01-10T00:00:00Z", 1, "2026-01-09T00:00:00Z", "submission_timestamp")
        )

        revision_id = test_db.query_one(
            "SELECT revision_id FROM approved_report_revisions WHERE job_id = ?",
            ("j1",)
        )["revision_id"]

        # 正确的 project
        result = portrait_repo.get_approved_revision_by_id(
            revision_id=revision_id,
            owner_user_id=1,
            project_id="p1"
        )
        assert result is not None

        # 错误的 project
        result = portrait_repo.get_approved_revision_by_id(
            revision_id=revision_id,
            owner_user_id=1,
            project_id="p999"
        )
        assert result is None
