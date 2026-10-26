from __future__ import annotations

import json
import sqlite3
from typing import Any

from ..db import Database
from .base import _decode_json, now_iso


class StudentStateRepository:
    def __init__(self, db: Database):
        self.db = db

    def save_snapshot(
        self,
        *,
        student_id: str,
        created_by: int,
        summary: dict[str, Any],
        mastery: list[dict[str, Any]],
        literacy: list[dict[str, Any]],
        evidence: dict[str, Any],
        source_report_ids: list[str],
        source_version: str,
        updated_at: str,
    ) -> None:
        payload = (
            student_id,
            created_by,
            json.dumps(summary, ensure_ascii=False),
            json.dumps(mastery, ensure_ascii=False),
            json.dumps(literacy, ensure_ascii=False),
            json.dumps(evidence, ensure_ascii=False),
            json.dumps(source_report_ids, ensure_ascii=False),
            source_version,
            updated_at,
        )
        exists = self.db.query_one(
            "SELECT student_id FROM student_state_snapshots WHERE student_id=? AND created_by=?",
            (student_id, created_by),
        )
        if exists is None:
            self.db.execute(
                """
                INSERT INTO student_state_snapshots(
                  student_id, created_by, summary_json, mastery_json, literacy_json,
                  evidence_json, source_report_ids_json, source_version, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                payload,
            )
            return
        self.db.execute(
            """
            UPDATE student_state_snapshots
            SET summary_json=?, mastery_json=?, literacy_json=?, evidence_json=?,
                source_report_ids_json=?, source_version=?, updated_at=?
            WHERE student_id=? AND created_by=?
            """,
            (
                payload[2],
                payload[3],
                payload[4],
                payload[5],
                payload[6],
                payload[7],
                payload[8],
                student_id,
                created_by,
            ),
        )

    def get_snapshot(self, *, student_id: str, created_by: int) -> dict[str, Any] | None:
        row = self.db.query_one(
            """
            SELECT student_id, created_by, summary_json, mastery_json, literacy_json,
                   evidence_json, source_report_ids_json, source_version, updated_at
            FROM student_state_snapshots
            WHERE student_id=? AND created_by=?
            """,
            (student_id, created_by),
        )
        if row is None:
            return None
        data = dict(row)
        return {
            "student_id": data["student_id"],
            "created_by": data["created_by"],
            "summary": _decode_json(str(data["summary_json"]), {}),
            "mastery": _decode_json(str(data["mastery_json"]), []),
            "literacy": _decode_json(str(data["literacy_json"]), []),
            "evidence": _decode_json(str(data["evidence_json"]), {}),
            "source_report_ids": _decode_json(str(data["source_report_ids_json"]), []),
            "source_version": data["source_version"],
            "updated_at": data["updated_at"],
        }


class StudentRepository:
    def __init__(self, db: Database):
        self.db = db

    def create_student(self, *, student_id: str, name: str, grade: str, created_by: int) -> dict[str, Any]:
        ts = now_iso()
        try:
            self.db.execute(
                """
                INSERT INTO students(student_id, name, grade, created_by, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (student_id, name, grade, created_by, ts, ts),
            )
        except sqlite3.IntegrityError as exc:
            raise ValueError("student already exists") from exc
        student = self.get_student(student_id=student_id, created_by=created_by)
        if student is None:
            raise ValueError("student create failed")
        return student

    def list_students(self, *, created_by: int) -> list[dict[str, Any]]:
        rows = self.db.query_all(
            """
            SELECT id, student_id, name, grade, created_by, created_at, updated_at
            FROM students
            WHERE created_by=?
            ORDER BY updated_at DESC, id DESC
            """,
            (created_by,),
        )
        return [dict(row) for row in rows]

    def get_student(self, *, student_id: str, created_by: int) -> dict[str, Any] | None:
        row = self.db.query_one(
            """
            SELECT id, student_id, name, grade, created_by, created_at, updated_at
            FROM students
            WHERE created_by=? AND student_id=?
            """,
            (created_by, student_id),
        )
        return dict(row) if row else None

    def update_student(
        self,
        *,
        student_id: str,
        created_by: int,
        name: str | None = None,
        grade: str | None = None,
    ) -> dict[str, Any] | None:
        parts: list[str] = []
        params: list[Any] = []
        if name is not None:
            parts.append("name=?")
            params.append(name)
        if grade is not None:
            parts.append("grade=?")
            params.append(grade)
        if not parts:
            return self.get_student(student_id=student_id, created_by=created_by)
        parts.append("updated_at=?")
        params.append(now_iso())
        params.extend([created_by, student_id])
        self.db.execute(
            f"UPDATE students SET {', '.join(parts)} WHERE created_by=? AND student_id=?",
            tuple(params),
        )
        return self.get_student(student_id=student_id, created_by=created_by)

    def list_latest_project_reports(self, *, student_id: str, created_by: int) -> list[dict[str, Any]]:
        rows = self.db.query_all(
            """
            SELECT
              j.job_id, j.student_id, j.status, j.created_at, j.updated_at, j.finished_at,
              j.paper_project_id AS project_id,
              p.title, p.subject, p.grade, p.student_count,
              (
                SELECT COUNT(*)
                FROM paper_questions q
                WHERE q.project_id = p.project_id
              ) AS question_count
            FROM analysis_jobs j
            JOIN analysis_results r ON r.job_id = j.job_id
            JOIN paper_projects p ON p.project_id = j.paper_project_id
            WHERE j.created_by=? AND j.student_id=? AND j.status='succeeded' AND j.paper_project_id IS NOT NULL
            ORDER BY COALESCE(j.finished_at, j.updated_at, j.created_at) DESC, j.job_id DESC
            """,
            (created_by, student_id),
        )
        latest_by_project: dict[str, dict[str, Any]] = {}
        for row in rows:
            item = dict(row)
            project_id = str(item.get("project_id") or "")
            if not project_id or project_id in latest_by_project:
                continue
            item["analyzed_at"] = item.get("finished_at") or item.get("updated_at") or item.get("created_at")
            latest_by_project[project_id] = item
        return list(latest_by_project.values())

    def get_latest_project_report(
        self,
        *,
        student_id: str,
        project_id: str,
        created_by: int,
    ) -> dict[str, Any] | None:
        row = self.db.query_one(
            """
            SELECT r.result_json
            FROM analysis_jobs j
            JOIN analysis_results r ON r.job_id = j.job_id
            WHERE j.created_by=? AND j.student_id=? AND j.paper_project_id=? AND j.status='succeeded'
            ORDER BY COALESCE(j.finished_at, j.updated_at, j.created_at) DESC, j.job_id DESC
            LIMIT 1
            """,
            (created_by, student_id, project_id),
        )
        if row is None:
            return None
        return _decode_json(str(row["result_json"]), None)
