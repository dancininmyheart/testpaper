"""学习画像证据仓储实现。

实现 ApprovedEvidencePort 接口，提供高效的批量查询：
1. 项目级批量读取（避免 N+1）
2. 最新审核版本选择
3. owner 隔离
4. legacy_unfrozen 排除
"""
from __future__ import annotations

from typing import Any
import json

from backend.application.ports.learning_evidence import ApprovedEvidencePort


class LearningPortraitRepository(ApprovedEvidencePort):
    """学习画像证据仓储。"""

    def __init__(self, db: Any):
        """
        Args:
            db: Database 实例（backend.infrastructure.db.Database）
        """
        self._db = db

    @staticmethod
    def _safe_get(row, key: str, default=None):
        """安全地从 sqlite3.Row 获取值。

        Args:
            row: sqlite3.Row 对象
            key: 列名
            default: 默认值

        Returns:
            列值或默认值
        """
        try:
            return row[key]
        except (KeyError, IndexError):
            return default

    def get_project_approved_evidence(
        self,
        *,
        project_id: str,
        owner_user_id: int,
        subject_key: str | None = None
    ) -> dict[int, dict[str, Any]]:
        """批量读取项目下所有学生的最新已审核证据。

        使用单次 JOIN 查询，避免 N+1 问题。
        """
        # 子查询：找到每个学生的最新 revision_id
        query = """
            WITH latest_revisions AS (
                SELECT
                    student_pk,
                    MAX(revision_id) as max_revision_id
                FROM approved_report_revisions
                WHERE project_id = ?
                  AND owner_user_id = ?
                  AND evidence_json IS NOT NULL  -- 排除 legacy_unfrozen
                GROUP BY student_pk
            )
            SELECT
                ar.student_pk,
                ar.student_id,
                ar.revision_id,
                ar.revision,
                ar.project_id,
                ar.job_id,
                ar.evidence_json,
                ar.learning_context_json,
                ar.context_hash,
                ar.reviewed_at,
                ar.reviewed_by,
                ar.observed_at,
                ar.time_source
            FROM approved_report_revisions ar
            INNER JOIN latest_revisions lr
                ON ar.student_pk = lr.student_pk
                AND ar.revision_id = lr.max_revision_id
            WHERE ar.project_id = ?
              AND ar.owner_user_id = ?
        """

        rows = self._db.query_all(query, (project_id, owner_user_id, project_id, owner_user_id))

        result = {}
        for row in rows:
            student_pk = row["student_pk"]

            # 解析 JSON 字段（带错误处理）
            try:
                evidence_json = json.loads(row["evidence_json"]) if row["evidence_json"] else {}
            except json.JSONDecodeError:
                # 损坏的 JSON，跳过该学生
                continue

            try:
                learning_context_json = (
                    json.loads(row["learning_context_json"])
                    if row["learning_context_json"]
                    else None
                )
            except (json.JSONDecodeError, KeyError):
                learning_context_json = None

            # 学科筛选（如果提供）
            if subject_key is not None and learning_context_json:
                ctx_subject = learning_context_json.get("subject_key")
                if ctx_subject != subject_key:
                    continue  # 跳过不匹配的学科

            result[student_pk] = {
                "student_id": row["student_id"],
                "student_pk": student_pk,
                "revision_id": row["revision_id"],
                "revision": self._safe_get(row, "revision", 1),
                "project_id": row["project_id"],
                "job_id": row["job_id"],
                "evidence_json": evidence_json,
                "learning_context_json": learning_context_json,
                "context_hash": self._safe_get(row, "context_hash"),
                "reviewed_at": row["reviewed_at"],
                "reviewed_by": row["reviewed_by"],
                "observed_at": row["observed_at"],
                "time_source": self._safe_get(row, "time_source", "unknown")
            }

        return result

    def get_student_approved_timeline(
        self,
        *,
        student_pk: int,
        owner_user_id: int,
        subject_key: str | None = None,
        limit: int = 12,
        offset: int = 0
    ) -> dict[str, Any]:
        """读取学生的已审核证据时间线。"""
        # 限制 limit 上限
        limit = min(max(1, limit), 50)

        # 主查询：按 observed_at 倒序
        query = """
            SELECT
                revision_id,
                project_id,
                job_id,
                evidence_json,
                learning_context_json,
                context_hash,
                reviewed_at,
                observed_at,
                time_source
            FROM approved_report_revisions
            WHERE student_pk = ?
              AND owner_user_id = ?
              AND evidence_json IS NOT NULL
            ORDER BY observed_at DESC, revision_id DESC
            LIMIT ? OFFSET ?
        """

        rows = self._db.query_all(query, (student_pk, owner_user_id, limit + 1, offset))

        # 检查是否有更多数据
        has_more = len(rows) > limit
        rows = rows[:limit]

        # 学科筛选
        revisions = []
        for row in rows:
            try:
                evidence_json = json.loads(row["evidence_json"]) if row["evidence_json"] else {}
            except json.JSONDecodeError:
                continue

            try:
                learning_context_json = (
                    json.loads(row["learning_context_json"])
                    if row["learning_context_json"]
                    else None
                )
            except (json.JSONDecodeError, KeyError):
                learning_context_json = None

            # 学科筛选
            if subject_key is not None and learning_context_json:
                ctx_subject = learning_context_json.get("subject_key")
                if ctx_subject != subject_key:
                    continue

            revisions.append({
                "revision_id": row["revision_id"],
                "project_id": row["project_id"],
                "job_id": row["job_id"],
                "evidence_json": evidence_json,
                "learning_context_json": learning_context_json,
                "context_hash": self._safe_get(row, "context_hash"),
                "reviewed_at": row["reviewed_at"],
                "observed_at": row["observed_at"],
                "time_source": self._safe_get(row, "time_source", "unknown")
            })

        # 获取学生信息
        student_row = self._db.query_one(
            "SELECT student_id FROM students WHERE id = ? AND created_by = ?",
            (student_pk, owner_user_id)
        )

        # 统计总数（学科筛选下的）
        count_query = """
            SELECT COUNT(*) as total
            FROM approved_report_revisions
            WHERE student_pk = ?
              AND owner_user_id = ?
              AND evidence_json IS NOT NULL
        """
        total_count = self._db.query_one(count_query, (student_pk, owner_user_id))["total"]

        return {
            "student_pk": student_pk,
            "student_id": student_row["student_id"] if student_row else "unknown",
            "total_count": total_count,
            "revisions": revisions,
            "has_more": has_more
        }

    def get_approved_revision_by_id(
        self,
        *,
        revision_id: int,
        owner_user_id: int,
        project_id: str | None = None
    ) -> dict[str, Any] | None:
        """根据 revision_id 读取单个已审核证据。

        Security: 必须验证 owner 和 project 匹配。
        """
        query = """
            SELECT
                revision_id,
                student_pk,
                student_id,
                project_id,
                job_id,
                evidence_json,
                payload_json,
                learning_context_json,
                context_hash,
                reviewed_at,
                reviewed_by,
                observed_at,
                time_source,
                revision,
                evidence_hash,
                source_result_hash
            FROM approved_report_revisions
            WHERE revision_id = ?
              AND owner_user_id = ?
        """

        params = [revision_id, owner_user_id]

        if project_id is not None:
            query += " AND project_id = ?"
            params.append(project_id)

        row = self._db.query_one(query, tuple(params))

        if not row:
            return None

        # 解析 JSON 字段（带错误处理）
        try:
            evidence_json = json.loads(row["evidence_json"]) if row["evidence_json"] else {}
        except json.JSONDecodeError:
            evidence_json = {}

        try:
            payload_json = json.loads(row["payload_json"]) if self._safe_get(row, "payload_json") else {}
        except json.JSONDecodeError:
            payload_json = {}

        try:
            learning_context_json = (
                json.loads(row["learning_context_json"])
                if self._safe_get(row, "learning_context_json")
                else None
            )
        except json.JSONDecodeError:
            learning_context_json = None

        return {
            "revision_id": row["revision_id"],
            "student_pk": row["student_pk"],
            "student_id": row["student_id"],
            "project_id": row["project_id"],
            "job_id": row["job_id"],
            "evidence_json": evidence_json,
            "payload_json": payload_json,
            "learning_context_json": learning_context_json,
            "context_hash": self._safe_get(row, "context_hash"),
            "reviewed_at": row["reviewed_at"],
            "reviewed_by": row["reviewed_by"],
            "observed_at": row["observed_at"],
            "time_source": self._safe_get(row, "time_source", "unknown"),
            "revision": row["revision"],
            "evidence_hash": self._safe_get(row, "evidence_hash"),
            "source_result_hash": self._safe_get(row, "source_result_hash")
        }

    def count_project_submission_coverage(
        self,
        *,
        project_id: str,
        owner_user_id: int
    ) -> dict[str, int]:
        """统计项目的提交与审核覆盖情况。

        注意：由于 analysis_jobs 中没有 project_id，submitted_student_count
        统计的是该用户所有提交的学生数，不限于特定项目。
        """
        # 已关联提交的学生数（从 analysis_jobs，不限项目）
        submitted_query = """
            SELECT COUNT(DISTINCT s.id) as count
            FROM analysis_jobs aj
            INNER JOIN students s ON aj.student_id = s.student_id AND aj.created_by = s.created_by
            WHERE aj.created_by = ?
        """

        submitted_count = self._db.query_one(submitted_query, (owner_user_id,))["count"]

        # 有冻结审核的学生数（限定项目）
        reviewed_query = """
            SELECT COUNT(DISTINCT student_pk) as count
            FROM approved_report_revisions
            WHERE project_id = ?
              AND owner_user_id = ?
              AND evidence_json IS NOT NULL
        """

        reviewed_count = self._db.query_one(reviewed_query, (project_id, owner_user_id))["count"]

        # legacy_unfrozen 数量（成功任务但无冻结正文，限定项目）
        legacy_query = """
            SELECT COUNT(*) as count
            FROM analysis_jobs aj
            LEFT JOIN approved_report_revisions ar
                ON aj.job_id = ar.job_id AND ar.project_id = ?
            WHERE aj.created_by = ?
              AND aj.status = 'succeeded'
              AND (ar.revision_id IS NULL OR ar.evidence_json IS NULL)
        """

        legacy_count = self._db.query_one(legacy_query, (project_id, owner_user_id))["count"]

        return {
            "submitted_student_count": submitted_count,
            "reviewed_student_count": reviewed_count,
            "legacy_unfrozen_count": legacy_count
        }
