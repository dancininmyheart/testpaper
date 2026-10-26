from __future__ import annotations

import json
from typing import Any

from ..db import Database
from .base import _decode_json, now_iso


class AnalysisRepository:
    def __init__(self, db: Database):
        self.db = db

    def create_job(
        self,
        *,
        job_id: str,
        student_id: str,
        input_mode: str,
        payload: dict[str, Any],
        created_by: int,
        paper_project_id: str | None = None,
    ) -> None:
        ts = now_iso()
        self.db.execute(
            """
            INSERT INTO analysis_jobs(
              job_id, student_id, input_mode, status, payload_json, stage_logs_json,
              created_by, attempt_count, error_message, created_at, updated_at,
              paper_project_id
            ) VALUES (?, ?, ?, 'queued', ?, '[]', ?, 0, NULL, ?, ?, ?)
            """,
            (job_id, student_id, input_mode, json.dumps(payload, ensure_ascii=False),
             created_by, ts, ts, paper_project_id),
        )

    def add_job_file(
        self,
        *,
        job_id: str,
        category: str,
        file_name: str,
        local_path: str,
        content_type: str | None,
        size_bytes: int,
    ) -> None:
        self.db.execute(
            """
            INSERT INTO analysis_job_files(job_id, category, file_name, local_path, content_type, size_bytes, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (job_id, category, file_name, local_path, content_type, size_bytes, now_iso()),
        )

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        row = self.db.query_one(
            """
            SELECT job_id, student_id, input_mode, status, payload_json, stage_logs_json, created_by,
                   attempt_count, error_message, created_at, updated_at, started_at, finished_at,
                   paper_project_id
            FROM analysis_jobs
            WHERE job_id=?
            """,
            (job_id,),
        )
        if row is None:
            return None
        data = dict(row)
        data["payload"] = _decode_json(str(data.pop("payload_json", "{}")), {})
        data["stage_logs"] = _decode_json(str(data.pop("stage_logs_json", "[]")), [])
        return data

    def list_job_files(self, job_id: str) -> list[dict[str, Any]]:
        rows = self.db.query_all(
            """
            SELECT id, job_id, category, file_name, local_path, content_type, size_bytes, created_at
            FROM analysis_job_files
            WHERE job_id=?
            ORDER BY id ASC
            """,
            (job_id,),
        )
        return [dict(row) for row in rows]

    def list_jobs(self, *, limit: int, created_by: int | None = None) -> list[dict[str, Any]]:
        if created_by is None:
            rows = self.db.query_all(
                """
                SELECT job_id, student_id, input_mode, status, created_by, attempt_count, error_message,
                       created_at, updated_at, started_at, finished_at, paper_project_id
                FROM analysis_jobs
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (limit,),
            )
        else:
            rows = self.db.query_all(
                """
                SELECT job_id, student_id, input_mode, status, created_by, attempt_count, error_message,
                       created_at, updated_at, started_at, finished_at, paper_project_id
                FROM analysis_jobs
                WHERE created_by=?
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (created_by, limit),
            )
        return [dict(row) for row in rows]

    def claim_next_queued_job(self) -> dict[str, Any] | None:
        with self.db.transaction():
            row = self.db.query_one(
                "SELECT job_id FROM analysis_jobs WHERE status='queued' ORDER BY created_at, job_id LIMIT 1"
            )
            if row is None:
                return None
            job_id = str(row["job_id"])
            ts = now_iso()
            updated = self.db.execute(
                """UPDATE analysis_jobs SET status='running', attempt_count=attempt_count+1,
                   error_message=NULL, started_at=?, updated_at=?
                   WHERE job_id=? AND status='queued'""", (ts, ts, job_id)
            )
            return self.get_job(job_id) if updated.rowcount == 1 else None

    def is_current_attempt(self, job_id: str, attempt_count: int) -> bool:
        return self.db.query_one(
            "SELECT 1 FROM analysis_jobs WHERE job_id=? AND status='running' AND attempt_count=?",
            (job_id, attempt_count),
        ) is not None

    def list_running_jobs(self) -> list[dict[str, Any]]:
        rows = self.db.query_all("SELECT job_id FROM analysis_jobs WHERE status='running'")
        return [job for row in rows if (job := self.get_job(str(row["job_id"]))) is not None]

    def mark_job_succeeded(self, job_id: str, *, stage_logs: list[dict[str, Any]],
                           expected_attempt_count: int | None = None) -> bool:
        ts = now_iso()
        condition = " AND status='running' AND attempt_count=?" if expected_attempt_count is not None else ""
        params = (ts, ts, json.dumps(stage_logs, ensure_ascii=False), job_id)
        if expected_attempt_count is not None:
            params += (expected_attempt_count,)
        return self.db.execute(
            "UPDATE analysis_jobs SET status='succeeded', updated_at=?, finished_at=?, stage_logs_json=? "
            "WHERE job_id=?" + condition, params,
        ).rowcount == 1

    def mark_job_failed(self, job_id: str, *, error_message: str,
                        stage_logs: list[dict[str, Any]] | None = None,
                        expected_attempt_count: int | None = None) -> bool:
        ts = now_iso()
        condition = " AND status='running' AND attempt_count=?" if expected_attempt_count is not None else ""
        params = (ts, ts, error_message[:4000], json.dumps(stage_logs or [], ensure_ascii=False), job_id)
        if expected_attempt_count is not None:
            params += (expected_attempt_count,)
        return self.db.execute(
            "UPDATE analysis_jobs SET status='failed', updated_at=?, finished_at=?, error_message=?, stage_logs_json=? "
            "WHERE job_id=?" + condition, params,
        ).rowcount == 1

    def mark_job_canceled(self, job_id: str) -> bool:
        return self.db.execute(
            "UPDATE analysis_jobs SET status='canceled', updated_at=?, finished_at=? WHERE job_id=? AND status='queued'",
            (now_iso(), now_iso(), job_id),
        ).rowcount == 1

    def update_job_payload(self, job_id: str, payload: dict[str, Any]) -> None:
        self.db.execute(
            "UPDATE analysis_jobs SET payload_json=? WHERE job_id=?",
            (json.dumps(payload, ensure_ascii=False), job_id),
        )

    def retry_job(self, job_id: str) -> bool:
        return self.db.execute(
            """UPDATE analysis_jobs SET status='queued', updated_at=?, started_at=NULL,
               finished_at=NULL, error_message=NULL, stage_logs_json='[]'
               WHERE job_id=? AND status IN ('failed', 'canceled')""", (now_iso(), job_id),
        ).rowcount == 1

    def recover_stale_running_jobs(self) -> int:
        ts = now_iso()
        with self.db.transaction():
            cur = self.db.execute(
                """UPDATE analysis_jobs SET status='failed', updated_at=?, finished_at=?,
                   error_message='WORKER_INTERRUPTED: previous worker stopped before completion'
                   WHERE status='running'""", (ts, ts)
            )
            return cur.rowcount

    def save_job_result(self, *, job_id: str, result: dict[str, Any]) -> None:
        ts = now_iso()
        self.db.execute(
            """INSERT INTO analysis_results(job_id, result_json, created_at, updated_at) VALUES (?, ?, ?, ?)
               ON CONFLICT(job_id) DO UPDATE SET result_json=excluded.result_json, updated_at=excluded.updated_at""",
            (job_id, json.dumps(result, ensure_ascii=False), ts, ts),
        )

    def get_job_result(self, job_id: str) -> dict[str, Any] | None:
        row = self.db.query_one("SELECT result_json FROM analysis_results WHERE job_id=?", (job_id,))
        if row is None:
            return None
        return _decode_json(str(row["result_json"]), None)

    def get_batch_results(self, batch_id: str) -> dict[str, Any]:
        rows = self.db.query_all(
            """SELECT j.job_id, r.result_json FROM analysis_batch_jobs b
               JOIN analysis_jobs j ON j.job_id=b.job_id
               JOIN analysis_results r ON r.job_id=j.job_id
               WHERE b.batch_id=? AND j.status='succeeded'""", (batch_id,),
        )
        return {str(row["job_id"]): _decode_json(str(row["result_json"]), None) for row in rows}

    def list_project_runs(self, *, project_id: str, created_by: int) -> list[dict[str, Any]]:
        rows = self.db.query_all(
            """
            SELECT
              j.job_id, j.student_id, j.input_mode, j.status, j.created_by,
              j.attempt_count, j.error_message, j.created_at, j.updated_at,
              j.started_at, j.finished_at, j.paper_project_id,
              CASE WHEN r.job_id IS NULL THEN 0 ELSE 1 END AS has_result
            FROM analysis_jobs j
            LEFT JOIN analysis_results r ON r.job_id = j.job_id
            WHERE j.paper_project_id=? AND j.created_by=?
            ORDER BY COALESCE(j.finished_at, j.updated_at, j.created_at) DESC, j.job_id DESC
            """,
            (project_id, created_by),
        )
        items: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["has_result"] = bool(item.get("has_result"))
            items.append(item)
        return items

    def get_project_run(self, *, project_id: str, job_id: str, created_by: int) -> dict[str, Any] | None:
        row = self.db.query_one(
            """
            SELECT
              j.job_id, j.student_id, j.input_mode, j.status, j.created_by,
              j.attempt_count, j.error_message, j.created_at, j.updated_at,
              j.started_at, j.finished_at, j.paper_project_id,
              CASE WHEN r.job_id IS NULL THEN 0 ELSE 1 END AS has_result
            FROM analysis_jobs j
            LEFT JOIN analysis_results r ON r.job_id = j.job_id
            WHERE j.paper_project_id=? AND j.job_id=? AND j.created_by=?
            """,
            (project_id, job_id, created_by),
        )
        if row is None:
            return None
        item = dict(row)
        item["has_result"] = bool(item.get("has_result"))
        return item


class BatchRepository:
    """批量分析聚合仓储（SRP：只管 batch/batch_jobs 两张表的 CRUD 与进度聚合）。"""

    def __init__(self, db: Database):
        self.db = db

    def create_batch(
        self,
        *,
        batch_id: str,
        created_by: int,
        total: int,
        input_mode: str,
        effective_mode: str,
        template_job_id: str | None,
        vision_profile: str | None,
        text_profile: str | None,
    ) -> None:
        ts = now_iso()
        self.db.execute(
            """
            INSERT INTO analysis_batches(
              batch_id, created_by, total, status, input_mode, template_job_id,
              vision_profile, text_profile, effective_mode, error_message,
              created_at, updated_at
            ) VALUES (?, ?, ?, 'queued', ?, ?, ?, ?, ?, NULL, ?, ?)
            """,
            (
                batch_id, created_by, total, input_mode, template_job_id,
                vision_profile, text_profile, effective_mode, ts, ts,
            ),
        )

    def add_job(self, *, batch_id: str, job_id: str, student_id: str, sort_order: int) -> None:
        self.db.execute(
            "INSERT INTO analysis_batch_jobs(batch_id, job_id, student_id, sort_order) VALUES (?, ?, ?, ?)",
            (batch_id, job_id, student_id, sort_order),
        )

    def get_batch(self, batch_id: str) -> dict[str, Any] | None:
        row = self.db.query_one(
            """
            SELECT batch_id, created_by, total, status, input_mode, template_job_id,
                   vision_profile, text_profile, effective_mode, error_message,
                   created_at, updated_at
            FROM analysis_batches WHERE batch_id=?
            """,
            (batch_id,),
        )
        return dict(row) if row else None

    def list_jobs(self, batch_id: str) -> list[dict[str, Any]]:
        """JOIN analysis_jobs 取出 batch 内每个 job 的实时状态。"""
        rows = self.db.query_all(
            """
            SELECT bj.student_id, bj.sort_order,
                   j.job_id, j.status, j.error_message, j.input_mode,
                   j.created_at, j.updated_at, j.started_at, j.finished_at,
                   CASE WHEN r.job_id IS NULL THEN 0 ELSE 1 END AS has_result
            FROM analysis_batch_jobs bj
            JOIN analysis_jobs j ON j.job_id = bj.job_id
            LEFT JOIN analysis_results r ON r.job_id = bj.job_id
            WHERE bj.batch_id=?
            ORDER BY bj.sort_order ASC
            """,
            (batch_id,),
        )
        items: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["has_result"] = bool(item.get("has_result"))
            items.append(item)
        return items

    def list_batch_ids(self, *, created_by: int | None, limit: int) -> list[str]:
        if created_by is None:
            rows = self.db.query_all(
                "SELECT batch_id FROM analysis_batches ORDER BY created_at DESC LIMIT ?",
                (limit,),
            )
        else:
            rows = self.db.query_all(
                "SELECT batch_id FROM analysis_batches WHERE created_by=? ORDER BY created_at DESC LIMIT ?",
                (created_by, limit),
            )
        return [str(row["batch_id"]) for row in rows]

    def update_status(self, batch_id: str, *, status: str, error_message: str | None = None) -> None:
        parts = ["status=?", "updated_at=?"]
        params: list[Any] = [status, now_iso()]
        if error_message is not None:
            parts.append("error_message=?")
            params.append(error_message[:4000])
        params.append(batch_id)
        self.db.execute(
            f"UPDATE analysis_batches SET {', '.join(parts)} WHERE batch_id=?",
            tuple(params),
        )


class AnalysisReviewRepository:
    def __init__(self, db: Database):
        self.db = db

    def approve_job(
        self,
        *,
        job_id: str,
        project_id: str,
        student_id: str,
        reviewed_by: int,
        expected_result_hash: str | None = None,
        score_overrides: list | None = None,
    ) -> dict[str, Any]:
        from .approved_evidence import freeze_approval
        with self.db.transaction():
            receipt = freeze_approval(self.db, job_id=job_id, project_id=project_id, student_id=student_id,
                                      reviewed_by=reviewed_by, reviewed_at=now_iso(),
                                      expected_result_hash=expected_result_hash, score_overrides=score_overrides)
            ts = receipt["reviewed_at"]
            self.db.execute("""INSERT INTO analysis_job_reviews
                (job_id,project_id,student_id,review_status,reviewed_by,reviewed_at,created_at,updated_at)
                VALUES (?,?,?,'approved',?,?,?,?) ON CONFLICT(job_id) DO UPDATE SET
                review_status='approved',reviewed_at=excluded.reviewed_at,updated_at=excluded.updated_at""",
                (job_id,project_id,student_id,reviewed_by,ts,ts,ts))
            row = dict(self.db.query_one("SELECT * FROM analysis_job_reviews WHERE job_id=?", (job_id,)))
            row.update(revision=receipt["revision"], evidence_hash=receipt["evidence_hash"])
            return row

    def list_approved_student_reports(self, *, student_id: str, created_by: int) -> list[dict[str, Any]]:
        has_revisions = self.db.query_one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='approved_report_revisions'") is not None
        sql = """
            SELECT
              r.job_id, r.project_id, r.student_id, r.reviewed_at,
              j.created_at, j.updated_at, j.finished_at,
              p.title, p.subject, p.grade,
              COALESCE(v.evidence_json, ar.result_json) AS result_json,
              COALESCE(v.payload_json, j.payload_json) AS payload_json,
              v.revision_id, v.revision, v.evidence_hash, v.observed_at, v.time_source
            FROM analysis_job_reviews r
            JOIN analysis_jobs j ON j.job_id = r.job_id
            JOIN analysis_results ar ON ar.job_id = r.job_id
            LEFT JOIN paper_projects p ON p.project_id = r.project_id
            LEFT JOIN approved_report_revisions v ON v.job_id=r.job_id AND
              v.revision=(SELECT MAX(v2.revision) FROM approved_report_revisions v2 WHERE v2.job_id=r.job_id)
            WHERE r.reviewed_by=? AND r.student_id=? AND r.review_status='approved'
            ORDER BY r.reviewed_at DESC, r.job_id DESC
            """
        if not has_revisions:
            sql = sql.replace("COALESCE(v.evidence_json, ar.result_json)", "ar.result_json").replace("COALESCE(v.payload_json, j.payload_json)", "j.payload_json")
            sql = sql.replace("v.revision_id, v.revision, v.evidence_hash, v.observed_at, v.time_source", "NULL AS revision_id, NULL AS revision, NULL AS evidence_hash, NULL AS observed_at, NULL AS time_source")
            sql = sql.replace("LEFT JOIN approved_report_revisions v ON v.job_id=r.job_id AND\n              v.revision=(SELECT MAX(v2.revision) FROM approved_report_revisions v2 WHERE v2.job_id=r.job_id)", "")
        rows = self.db.query_all(sql, (created_by, student_id))
        items: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["result"] = _decode_json(str(item.pop("result_json", "{}")), {})
            item["payload"] = _decode_json(str(item.pop("payload_json", "{}")), {})
            item["lineage_status"] = "frozen" if item.get("revision") else "legacy_unfrozen"
            items.append(item)
        return items
