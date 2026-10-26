from __future__ import annotations

import json
from typing import Any

from ..db import Database
from .base import _decode_json, now_iso


class GenerationRepository:
    def __init__(self, db: Database):
        self.db = db

    @staticmethod
    def _decode(row) -> dict[str, Any] | None:
        if row is None:
            return None
        data = dict(row)
        data["payload"] = _decode_json(str(data.pop("payload_json", "{}")), {})
        return data

    def create_job(self, *, job_id: str, project_id: str, created_by: int, payload: dict[str, Any]) -> None:
        ts = now_iso()
        self.db.execute(
            """INSERT INTO paper_generation_jobs(job_id, project_id, created_by, status, payload_json,
               created_at, updated_at) VALUES (?, ?, ?, 'queued', ?, ?, ?)""",
            (job_id, project_id, created_by, json.dumps(payload, ensure_ascii=False), ts, ts),
        )

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        return self._decode(self.db.query_one("SELECT * FROM paper_generation_jobs WHERE job_id=?", (job_id,)))

    def get_active_project_job(self, project_id: str) -> dict[str, Any] | None:
        return self._decode(self.db.query_one(
            "SELECT * FROM paper_generation_jobs WHERE project_id=? AND status IN ('queued','running')",
            (project_id,),
        ))

    def get_latest_project_job(self, project_id: str) -> dict[str, Any] | None:
        return self._decode(self.db.query_one(
            "SELECT * FROM paper_generation_jobs WHERE project_id=? ORDER BY rowid DESC LIMIT 1",
            (project_id,),
        ))

    def claim_next_queued_job(self) -> dict[str, Any] | None:
        with self.db.transaction():
            row = self.db.query_one(
                "SELECT job_id FROM paper_generation_jobs WHERE status='queued' ORDER BY created_at, job_id LIMIT 1"
            )
            if row is None:
                return None
            job_id = str(row["job_id"])
            ts = now_iso()
            updated = self.db.execute(
                """UPDATE paper_generation_jobs SET status='running', attempt_count=attempt_count+1,
                   started_at=?, updated_at=?, error_message=NULL WHERE job_id=? AND status='queued'""",
                (ts, ts, job_id),
            )
            return self.get_job(job_id) if updated.rowcount == 1 else None

    def is_current_attempt(self, job_id: str, attempt_count: int) -> bool:
        return self.db.query_one(
            "SELECT 1 FROM paper_generation_jobs WHERE job_id=? AND status='running' AND attempt_count=?",
            (job_id, attempt_count),
        ) is not None

    def _finish(self, job_id: str, *, status: str, error_message: str | None, expected_attempt_count: int) -> bool:
        ts = now_iso()
        return self.db.execute(
            """UPDATE paper_generation_jobs SET status=?, error_message=?, updated_at=?, finished_at=?
               WHERE job_id=? AND status='running' AND attempt_count=?""",
            (status, error_message[:4000] if error_message else None, ts, ts, job_id, expected_attempt_count),
        ).rowcount == 1

    def mark_job_succeeded(self, job_id: str, *, expected_attempt_count: int) -> bool:
        return self._finish(job_id, status="succeeded", error_message=None, expected_attempt_count=expected_attempt_count)

    def mark_job_failed(self, job_id: str, *, error_message: str, expected_attempt_count: int) -> bool:
        return self._finish(job_id, status="failed", error_message=error_message, expected_attempt_count=expected_attempt_count)

    def retry_job(self, job_id: str) -> bool:
        return self.db.execute(
            """UPDATE paper_generation_jobs SET status='queued', updated_at=?, started_at=NULL,
               finished_at=NULL, error_message=NULL WHERE job_id=? AND status IN ('failed','canceled')""",
            (now_iso(), job_id),
        ).rowcount == 1

    def mark_job_canceled(self, job_id: str) -> bool:
        ts = now_iso()
        return self.db.execute(
            "UPDATE paper_generation_jobs SET status='canceled', updated_at=?, finished_at=? WHERE job_id=? AND status='queued'",
            (ts, ts, job_id),
        ).rowcount == 1

    def list_running_jobs(self) -> list[dict[str, Any]]:
        return [self._decode(row) for row in self.db.query_all("SELECT * FROM paper_generation_jobs WHERE status='running'")]
