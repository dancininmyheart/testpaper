from __future__ import annotations

import json
from typing import Any

from ..db import Database
from .base import _decode_json, now_iso
from backend.domain.errors import ProjectConflict


class PaperRepository:
    _VIEW_COLUMNS = "project_id,title,subject,grade,status,student_count,paper_page_count,answer_key_source,error_message,created_by,created_at,updated_at"
    def __init__(self, db: Database):
        self.db = db

    # --- PaperProject CRUD ---

    def create_project(
        self,
        *,
        project_id: str,
        title: str,
        subject: str,
        grade: str,
        created_by: int,
    ) -> None:
        ts = now_iso()
        self.db.execute(
            """
            INSERT INTO paper_projects(
              project_id, title, subject, grade, status, created_by, created_at, updated_at
            ) VALUES (?, ?, ?, ?, 'draft', ?, ?, ?)
            """,
            (project_id, title, subject, grade, created_by, ts, ts),
        )

    def get_project(self, project_id: str) -> dict[str, Any] | None:
        row = self.db.query_one(
            "SELECT * FROM paper_projects WHERE project_id=?", (project_id,)
        )
        return dict(row) if row else None

    def list_projects(self, *, limit: int, created_by: int | None = None) -> list[dict[str, Any]]:
        if created_by is None:
            rows = self.db.query_all(
                "SELECT * FROM paper_projects ORDER BY created_at DESC LIMIT ?",
                (limit,),
            )
        else:
            rows = self.db.query_all(
                "SELECT * FROM paper_projects WHERE created_by=? ORDER BY created_at DESC LIMIT ?",
                (created_by, limit),
            )
        return [dict(row) for row in rows]

    def get_project_access(self, project_id: str) -> dict[str, Any] | None:
        row = self.db.query_one("SELECT project_id,created_by,status FROM paper_projects WHERE project_id=?", (project_id,))
        return dict(row) if row else None

    def _add_counts(self, projects: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not projects:
            return projects
        ids = tuple(project["project_id"] for project in projects)
        marks = ",".join("?" for _ in ids)
        for table, field in (("paper_questions", "question_count"), ("paper_reference_answers", "reference_answer_count")):
            counts = self.db.query_all(
                f"SELECT project_id,COUNT(*) AS n FROM {table} WHERE project_id IN ({marks}) GROUP BY project_id", ids,
            )
            by_id = {row["project_id"]: row["n"] for row in counts}
            for project in projects:
                project[field] = by_id.get(project["project_id"], 0)
        return projects

    def list_project_summaries(self, *, limit: int, created_by: int | None = None) -> list[dict[str, Any]]:
        where = " WHERE created_by=?" if created_by is not None else ""
        params = (created_by, limit) if created_by is not None else (limit,)
        rows = self.db.query_all(f"SELECT {self._VIEW_COLUMNS} FROM paper_projects{where} ORDER BY created_at DESC LIMIT ?", params)
        return self._add_counts([dict(row) for row in rows])

    def get_project_summary(self, project_id: str) -> dict[str, Any] | None:
        row = self.db.query_one(f"SELECT {self._VIEW_COLUMNS} FROM paper_projects WHERE project_id=?", (project_id,))
        return self._add_counts([dict(row)])[0] if row else None

    def _update_project_status_internal(
        self,
        project_id: str,
        *,
        status: str,
        error_message: str | None = None,
        paper_page_count: int | None = None,
        answer_key_source: str | None = None,
        expected_status: str | None = None,
    ) -> bool:
        """Private status writer. Use ProjectStateService.transition() instead. See ADR-0006."""
        parts: list[str] = ["status=?", "updated_at=?"]
        params: list[Any] = [status, now_iso()]
        if error_message is not None:
            parts.append("error_message=?")
            params.append(error_message[:4000])
        elif status != "error":
            parts.append("error_message=NULL")
        if paper_page_count is not None:
            parts.append("paper_page_count=?")
            params.append(paper_page_count)
        if answer_key_source is not None:
            parts.append("answer_key_source=?")
            params.append(answer_key_source)
        params.append(project_id)
        where = "project_id=?"
        if expected_status is not None:
            where += " AND status=?"
            params.append(expected_status)
        cur = self.db.execute(
            f"UPDATE paper_projects SET {', '.join(parts)} WHERE {where}",
            tuple(params),
        )
        return cur.rowcount == 1

    def increment_project_student_count(self, project_id: str) -> None:
        self.db.execute(
            "UPDATE paper_projects SET student_count=student_count+1, updated_at=? WHERE project_id=?",
            (now_iso(), project_id),
        )

    def count_active_jobs_for_project(self, project_id: str) -> int:
        """Return the number of queued or running jobs for a given paper project."""
        row = self.db.query_one(
            """SELECT
              (SELECT COUNT(*) FROM analysis_jobs WHERE paper_project_id=? AND status IN ('queued', 'running')) +
              (SELECT COUNT(*) FROM paper_generation_jobs WHERE project_id=? AND status IN ('queued', 'running')) AS cnt""",
            (project_id, project_id),
        )
        return int(row["cnt"]) if row else 0

    def delete_project(self, project_id: str) -> bool:
        """Delete the workspace, retaining original results and approved snapshots."""
        with self.db.transaction():
            if self.get_project(project_id) is None:
                return False
            for table, key in (("analysis_jobs", "paper_project_id"), ("paper_generation_jobs", "project_id"),
                               ("question_variant_jobs", "project_id")):
                if self.db.query_one(f"SELECT 1 FROM {table} WHERE {key}=? AND status='running' LIMIT 1", (project_id,)):
                    raise ProjectConflict("project has running jobs; wait for completion before deleting")
                self.db.execute(
                    f"UPDATE {table} SET status='canceled', updated_at=?, finished_at=? WHERE {key}=? AND status='queued'",
                    (now_iso(), now_iso(), project_id),
                )
            for table in ("paper_question_images", "paper_project_files", "paper_questions", "paper_reference_answers", "paper_projects"):
                self.db.execute(f"DELETE FROM {table} WHERE project_id=?", (project_id,))
            return True

    # --- PaperProjectFiles ---

    def add_project_file(
        self,
        *,
        project_id: str,
        category: str,
        file_name: str,
        local_path: str,
        content_type: str | None,
        size_bytes: int,
    ) -> int:
        cur = self.db.execute(
            """
            INSERT INTO paper_project_files(
              project_id, category, file_name, local_path, content_type, size_bytes, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (project_id, category, file_name, local_path, content_type, size_bytes, now_iso()),
        )
        return int(cur.lastrowid)

    def list_project_files(self, project_id: str) -> list[dict[str, Any]]:
        rows = self.db.query_all(
            "SELECT * FROM paper_project_files WHERE project_id=? ORDER BY id ASC",
            (project_id,),
        )
        return [dict(row) for row in rows]

    # --- PaperQuestions ---

    def save_questions(
        self,
        *,
        project_id: str,
        questions: list[dict[str, Any]],
    ) -> None:
        ts = now_iso()
        for idx, q in enumerate(questions):
            qid = str(q.get("question_id") or f"Q{idx + 1}")
            qtype = str(q.get("question_type") or "unknown")
            content = str(q.get("content") or q.get("problem_text") or "")
            max_score = q.get("max_score")
            if isinstance(max_score, str):
                try:
                    max_score = float(max_score)
                except (ValueError, TypeError):
                    max_score = None
            page_index = q.get("page_index") or q.get("paper_page_index")
            if isinstance(page_index, str):
                try:
                    page_index = int(page_index)
                except (ValueError, TypeError):
                    page_index = None
            skill_tags = json.dumps(q.get("skill_tags") or [], ensure_ascii=False)
            confidence = q.get("confidence")
            if isinstance(confidence, str):
                try:
                    confidence = float(confidence)
                except (ValueError, TypeError):
                    confidence = None
            raw_json = json.dumps(q.get("raw", q), ensure_ascii=False)
            sort_order = idx + 1
            parent_qid = q.get("parent_question_id")
            self.db.execute(
                """
                INSERT OR REPLACE INTO paper_questions(
                  project_id, question_id, question_no, question_type, content,
                  max_score, page_index, skill_tags, confidence, raw_json,
                  sort_order, parent_question_id, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    project_id, qid, str(q.get("question_no", "")), qtype,
                    content, max_score, page_index, skill_tags, confidence,
                    raw_json, sort_order, parent_qid, ts, ts,
                ),
            )

    def get_questions(self, project_id: str) -> list[dict[str, Any]]:
        rows = self.db.query_all(
            "SELECT * FROM paper_questions WHERE project_id=? ORDER BY sort_order ASC",
            (project_id,),
        )
        result: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["skill_tags"] = _decode_json(str(item.get("skill_tags", "[]")), [])
            item["raw"] = _decode_json(str(item.get("raw_json", "{}")), {})
            result.append(item)
        return result

    # --- PaperReferenceAnswers ---

    def save_reference_answers(
        self,
        *,
        project_id: str,
        answers: list[dict[str, Any]],
    ) -> None:
        from backend.domain.learning_evidence import reference_content_hash, reference_source
        ts = now_iso()
        with self.db.transaction():
            for a in answers:
                qid = str(a.get("question_id") or "")
                if not qid:
                    continue
                answer_text = a.get("answer_text")
                if not isinstance(answer_text, str) or not answer_text.strip():
                    answer_text = a.get("reference_answer_text")
                final_answer = a.get("final_answer")
                if not isinstance(final_answer, str) or not final_answer.strip():
                    final_answer = a.get("reference_final_answer")
                steps = a.get("steps")
                if not isinstance(steps, list) or not steps:
                    steps = a.get("reference_steps")
                if not isinstance(steps, list):
                    steps = []
                analysis = a.get("analysis")
                if not isinstance(analysis, str) or not analysis.strip():
                    analysis = ""
                raw = {**(a.get("raw") if isinstance(a.get("raw"), dict) else {}), **a}
                raw.pop("raw", None)
                raw.pop("raw_json", None)
                sub = str(a.get("sub_question_id") or raw.get("sub_question_id") or "")
                source = reference_source(a)
                digest = reference_content_hash(dict(a, sub_question_id=sub, source=source,
                                                     answer_text=answer_text, final_answer=final_answer,
                                                     steps=steps, analysis=analysis))
                self.db.execute(
                    """
                    INSERT INTO paper_reference_answers(
                      project_id, question_id, sub_question_id, answer_text, final_answer, steps,
                      analysis, source, confidence, warnings, raw_json, created_at, content_hash
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(project_id,question_id,sub_question_id) DO UPDATE SET
                      answer_text=excluded.answer_text, final_answer=excluded.final_answer,
                      steps=excluded.steps, analysis=excluded.analysis, source=excluded.source,
                      confidence=excluded.confidence, warnings=excluded.warnings, raw_json=excluded.raw_json,
                      content_hash=excluded.content_hash,
                      review_status=CASE WHEN paper_reference_answers.content_hash=excluded.content_hash
                                         THEN paper_reference_answers.review_status ELSE 'unreviewed' END,
                      reviewed_by=CASE WHEN paper_reference_answers.content_hash=excluded.content_hash
                                       THEN paper_reference_answers.reviewed_by ELSE NULL END,
                      reviewed_at=CASE WHEN paper_reference_answers.content_hash=excluded.content_hash
                                       THEN paper_reference_answers.reviewed_at ELSE NULL END,
                      reviewed_manifest_hash=CASE WHEN paper_reference_answers.content_hash=excluded.content_hash
                                       THEN paper_reference_answers.reviewed_manifest_hash ELSE NULL END
                    """,
                    (
                        project_id, qid, sub,
                        str(answer_text or ""),
                        final_answer,
                        json.dumps(steps, ensure_ascii=False),
                        analysis,
                        source,
                        a.get("confidence"),
                        json.dumps(a.get("warnings", []), ensure_ascii=False),
                        json.dumps(raw, ensure_ascii=False),
                        ts, digest,
                    ),
                )

    def get_reference_answers(self, project_id: str) -> list[dict[str, Any]]:
        from backend.domain.learning_evidence import reference_content_hash, reference_source
        rows = self.db.query_all(
            "SELECT * FROM paper_reference_answers WHERE project_id=? ORDER BY id ASC",
            (project_id,),
        )
        result: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["steps"] = _decode_json(str(item.get("steps", "[]")), [])
            item["warnings"] = _decode_json(str(item.get("warnings", "[]")), [])
            item["raw"] = _decode_json(str(item.get("raw_json", "{}")), {})
            item["reference_source"] = reference_source(item)
            item["content_hash"] = reference_content_hash(item)
            item["reference_content_hash"] = item["content_hash"]
            item["reference_review_status"] = item["review_status"]
            result.append(item)
        manifest = self._reference_manifest_hash(project_id, result)
        for item in result:
            if item["reviewed_manifest_hash"] != manifest:
                item["review_status"] = item["reference_review_status"] = "unreviewed"
        return result

    def reference_manifest_hash(self, project_id: str) -> str:
        return self._reference_manifest_hash(project_id, self.get_reference_answers(project_id))

    def _reference_manifest_hash(self, project_id: str, references: list[dict[str, Any]]) -> str:
        from backend.domain.learning_evidence import canonical_payload_hash
        questions = [{key: q.get(key) for key in (
            "question_id", "parent_question_id", "content", "max_score", "skill_tags", "raw"
        )} for q in self.get_questions(project_id)]
        answers = [{key: a.get(key) for key in ("question_id", "sub_question_id", "content_hash")}
                   for a in references]
        questions.sort(key=lambda q: str(q["question_id"]))
        answers.sort(key=lambda a: (a["question_id"], a["sub_question_id"]))
        return canonical_payload_hash({"questions": questions, "answers": answers})

    def approve_reference_manifest(self, project_id: str, *, actor_user_id: int | None,
                                   expected_manifest_hash: str) -> None:
        from backend.domain.errors import ProjectConflict
        with self.db.transaction():
            if expected_manifest_hash != self.reference_manifest_hash(project_id):
                raise ProjectConflict("reference answers changed; refresh before confirming")
            self.db.execute("""UPDATE paper_reference_answers SET review_status='approved',
                reviewed_by=?, reviewed_at=?, reviewed_manifest_hash=? WHERE project_id=?""",
                (actor_user_id, now_iso(), expected_manifest_hash, project_id))

    def update_job_paper_project_id(self, job_id: str, project_id: str) -> None:
        self.db.execute(
            "UPDATE analysis_jobs SET paper_project_id=? WHERE job_id=?",
            (project_id, job_id),
        )

    def update_job_payload(self, job_id: str, payload: dict[str, Any]) -> None:
        self.db.execute(
            "UPDATE analysis_jobs SET payload_json=? WHERE job_id=?",
            (json.dumps(payload, ensure_ascii=False), job_id),
        )

    def create_paper_analysis_job(
        self,
        *,
        job_id: str,
        student_id: str,
        payload: dict[str, Any],
        created_by: int,
        paper_project_id: str,
    ) -> None:
        """Create an analysis job with full payload in one atomic write."""
        ts = now_iso()
        self.db.execute(
            """
            INSERT INTO analysis_jobs(
              job_id, student_id, input_mode, status, payload_json, stage_logs_json,
              created_by, attempt_count, error_message, created_at, updated_at,
              paper_project_id
            ) VALUES (?, ?, ?, 'queued', ?, '[]', ?, 0, NULL, ?, ?, ?)
            """,
            (job_id, student_id, str(payload.get("input_mode", "")),
             json.dumps(payload, ensure_ascii=False),
             created_by, ts, ts, paper_project_id),
        )

    def update_project_data(self, project_id: str, **fields: Any) -> None:
        """Update JSON data columns on a paper project."""
        set_parts: list[str] = ["updated_at=?"]
        params: list[Any] = [now_iso()]
        extra_updates: dict[str, Any] = {}
        for key, value in fields.items():
            if key in {"score_review_data", "final_report_data"}:
                set_parts.append(f"{key}=?")
                params.append(json.dumps(value, ensure_ascii=False) if isinstance(value, dict) else value)
            elif key in {"generated_paper_path", "generated_paper_pdf_path", "generated_paper_error"}:
                extra_updates[key] = value
        if extra_updates:
            existing = self.get_project_extra(project_id) or {}
            existing.update(extra_updates)
            set_parts.append("extra_data=?")
            params.append(json.dumps(existing, ensure_ascii=False))
        params.append(project_id)
        self.db.execute(
            f"UPDATE paper_projects SET {', '.join(set_parts)} WHERE project_id=?",
            tuple(params),
        )

    def get_project_extra(self, project_id: str) -> dict[str, Any] | None:
        row = self.db.query_one(
            "SELECT extra_data FROM paper_projects WHERE project_id=?", (project_id,)
        )
        if row is None:
            return None
        raw = row["extra_data"]
        if isinstance(raw, str):
            try:
                return json.loads(raw)
            except (json.JSONDecodeError, TypeError):
                return {}
        return raw or {}

    def publish_generated_pdf_if_current(self, project_id: str, *, markdown_path: str, pdf_path: str) -> bool:
        with self.db.transaction():
            extra = self.get_project_extra(project_id) or {}
            if extra.get("generated_paper_path") != markdown_path:
                return False
            self.update_project_data(project_id, generated_paper_pdf_path=pdf_path)
            return True

    def save_final_report(self, project_id: str, *, report_data: dict[str, Any]) -> None:
        ts = now_iso()
        self.db.execute(
            "UPDATE paper_projects SET final_report_data=?, updated_at=? WHERE project_id=?",
            (json.dumps(report_data, ensure_ascii=False), ts, project_id),
        )

    # --- PaperQuestionImages ---

    def save_question_image(
        self,
        *,
        project_id: str,
        question_id: str,
        file_id: int,
        page_index: int = 0,
        sort_order: int = 0,
    ) -> None:
        self.db.execute(
            "INSERT INTO paper_question_images(project_id, question_id, file_id, page_index, sort_order, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (project_id, question_id, file_id, page_index, sort_order, now_iso()),
        )

    def get_question_images(self, project_id: str) -> list[dict[str, Any]]:
        rows = self.db.query_all(
            """SELECT pqi.*, ppf.file_name, ppf.local_path, ppf.content_type, ppf.category AS file_category
               FROM paper_question_images pqi
                 JOIN paper_project_files ppf ON pqi.file_id = ppf.id AND pqi.project_id = ppf.project_id
               WHERE pqi.project_id=?
                 ORDER BY pqi.sort_order ASC, pqi.file_id ASC""",
            (project_id,),
        )
        return [dict(row) for row in rows]

    def delete_question_images(self, project_id: str) -> None:
        self.db.execute("DELETE FROM paper_question_images WHERE project_id=?", (project_id,))

    # --- MinerU State ---

    def update_mineru_state(self, project_id: str, state: dict[str, Any]) -> None:
        self.db.execute(
            "UPDATE paper_projects SET mineru_state=?, updated_at=? WHERE project_id=?",
            (json.dumps(state, ensure_ascii=False), now_iso(), project_id),
        )

    def get_mineru_state(self, project_id: str) -> dict[str, Any]:
        row = self.db.query_one(
            "SELECT mineru_state FROM paper_projects WHERE project_id=?", (project_id,)
        )
        if row is None:
            return {}
        raw = row[0]
        if isinstance(raw, str):
            try:
                return json.loads(raw)
            except (json.JSONDecodeError, TypeError):
                return {}
        return raw or {}

    def clear_mineru_state(self, project_id: str) -> None:
        self.update_mineru_state(project_id, {})

    def set_mineru_artifact_dir(self, project_id: str, artifact_dir: str) -> None:
        self.db.execute(
            "UPDATE paper_projects SET mineru_artifact_dir=?, updated_at=? WHERE project_id=?",
            (artifact_dir, now_iso(), project_id),
        )

    def get_mineru_artifact_dir(self, project_id: str) -> str | None:
        row = self.db.query_one(
            "SELECT mineru_artifact_dir FROM paper_projects WHERE project_id=?", (project_id,)
        )
        if row is None:
            return None
        val = row[0]
        return str(val) if val else None
