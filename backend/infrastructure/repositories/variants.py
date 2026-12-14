from __future__ import annotations

import json
from typing import Any

from ..db import Database
from .base import _decode_json, now_iso


class VariantRepository:
    def __init__(self, db: Database):
        self.db = db

    @staticmethod
    def _decode(row) -> dict[str, Any] | None:
        if row is None:
            return None
        data = dict(row)
        data["issues"] = _decode_json(data.pop("issues_json"), [])
        if "payload_json" in data:
            data["payload"] = _decode_json(data.pop("payload_json"), {})
            data["config"] = _decode_json(data.pop("config_json"), {})
        return data

    def create_job(self, *, job_id: str, created_by: int, project_id: str | None,
                   question_id: str | None, parent_job_id: str | None, request_id: str,
                   input_hash: str, payload: dict, config: dict) -> None:
        ts = now_iso()
        self.db.execute(
            """INSERT INTO question_variant_jobs(job_id,created_by,project_id,question_id,
               parent_job_id,source_kind,request_id,input_hash,payload_json,config_json,
               created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (job_id, created_by, project_id, question_id, parent_job_id,
             "project" if project_id is not None else "image", request_id, input_hash,
             json.dumps(payload, ensure_ascii=False), json.dumps(config, ensure_ascii=False), ts, ts),
        )

    def get_job(self, job_id: str) -> dict | None:
        return self._decode(self.db.query_one(
            "SELECT * FROM question_variant_jobs WHERE job_id=?", (job_id,)
        ))

    def figure_path(self, project_id: str, root_id: str, file_id: int) -> str | None:
        """Only a linked illustration of this question or one of its parts."""
        row = self.db.query_one(
            """SELECT f.local_path FROM paper_project_files f
               JOIN paper_question_images i ON i.project_id=f.project_id AND i.file_id=f.id
               JOIN paper_questions q ON q.project_id=i.project_id AND q.question_id=i.question_id
               WHERE f.project_id=? AND f.id=? AND f.category='question_images'
                 AND (q.question_id=? OR q.parent_question_id=?) LIMIT 1""",
            (project_id, file_id, root_id, root_id),
        )
        return row["local_path"] if row else None

    def get_request(self, created_by: int, request_id: str) -> dict | None:
        return self._decode(self.db.query_one(
            "SELECT * FROM question_variant_jobs WHERE created_by=? AND request_id=?",
            (created_by, request_id),
        ))

    def list_jobs(self, *, actor_user_id: int, is_admin: bool, project_id: str | None = None,
                  question_id: str | None = None, limit: int = 30, offset: int = 0) -> list[dict]:
        filters = ["(v.project_id IS NULL OR p.project_id IS NOT NULL)"]
        params = []
        if not is_admin:
            filters.append("CASE WHEN v.project_id IS NULL THEN v.created_by ELSE p.created_by END = ?")
            params.append(actor_user_id)
        if project_id is not None:
            filters.append("v.project_id=?")
            params.append(project_id)
        if question_id is not None:
            filters.append("v.question_id=?")
            params.append(question_id)
        rows = self.db.query_all(
            f"""SELECT v.job_id,v.created_by,v.project_id,v.question_id,v.parent_job_id,v.source_kind,
                v.status,v.stage,v.attempts,v.outcome,v.issues_json,v.created_at,v.updated_at,v.finished_at
                FROM question_variant_jobs v LEFT JOIN paper_projects p ON p.project_id=v.project_id
                WHERE {' AND '.join(filters)} ORDER BY v.created_at DESC, v.rowid DESC LIMIT ? OFFSET ?""",
            (*params, limit, offset),
        )
        return [self._decode(row) for row in rows]

    def claim_next_queued_job(self) -> dict | None:
        with self.db.transaction():
            row = self.db.query_one(
                "SELECT job_id FROM question_variant_jobs WHERE status='queued' ORDER BY created_at, rowid LIMIT 1"
            )
            if row is None:
                return None
            self.db.execute(
                """UPDATE question_variant_jobs SET status='running', stage='prepare',
                   execution_no=execution_no+1, updated_at=? WHERE job_id=?""",
                (now_iso(), row["job_id"]),
            )
            return self.get_job(row["job_id"])

    def recover_stale_running_jobs(self) -> int:
        return self.db.execute(
            """UPDATE question_variant_jobs SET status='queued', stage='queued', attempts=0,
               updated_at=? WHERE status='running'""", (now_iso(),)
        ).rowcount

    def progress(self, job_id: str, execution_no: int, stage: str, attempts: int) -> bool:
        return self.db.execute(
            """UPDATE question_variant_jobs SET stage=?, attempts=?, updated_at=?
               WHERE job_id=? AND status='running' AND execution_no=?""",
            (stage, attempts, now_iso(), job_id, execution_no),
        ).rowcount == 1

    def finish(self, job_id: str, execution_no: int, *, outcome: str, stage: str,
               attempts: int, issues: list[str]) -> bool:
        ts = now_iso()
        return self.db.execute(
            """UPDATE question_variant_jobs SET status=?, outcome=?, stage=?, attempts=?,
               issues_json=?, updated_at=?, finished_at=?
               WHERE job_id=? AND status='running' AND execution_no=?""",
            ("failed" if outcome == "error" else "succeeded", outcome, stage, attempts,
             json.dumps(issues, ensure_ascii=False), ts, ts, job_id, execution_no),
        ).rowcount == 1
