"""Append-only approval revisions in the main application database."""
import json

from backend.domain.learning_evidence import report_time
from backend.domain.score_review import apply_score_overrides
from backend.domain.errors import ProjectConflict
from backend.domain.learning_evidence import canonical_payload_hash
from backend.application.evidence_freezer import freeze_learning_context


def freeze_approval(db, *, job_id, project_id, student_id, reviewed_by, reviewed_at,
                    expected_result_hash=None, score_overrides=None):
    job = db.query_one("""SELECT j.*, r.result_json FROM analysis_jobs j
        JOIN analysis_results r ON r.job_id=j.job_id WHERE j.job_id=?""", (job_id,))
    if not job:
        raise LookupError("analysis result not found")
    job = dict(job)
    if job["created_by"] != reviewed_by or job["student_id"] != student_id or job.get("paper_project_id") != project_id:
        raise LookupError("analysis result not found")
    if job["status"] != "succeeded":
        raise ProjectConflict("only a completed analysis result can be approved")
    result = json.loads(job["result_json"])
    digest = canonical_payload_hash(result)
    if score_overrides and not expected_result_hash:
        raise ValueError("expected_result_hash is required for score overrides")
    if expected_result_hash is not None and expected_result_hash != digest:
        raise ProjectConflict("report changed; refresh and review again")
    if score_overrides:
        result = apply_score_overrides(result, score_overrides, reviewed_by=reviewed_by, reviewed_at=reviewed_at)
    evidence_hash = canonical_payload_hash(result)
    latest = db.query_one("SELECT * FROM approved_report_revisions WHERE job_id=? ORDER BY revision DESC LIMIT 1", (job_id,))
    if latest and latest["evidence_hash"] == evidence_hash:
        return dict(latest)
    payload = json.loads(job.get("payload_json") or "")
    observed_at, time_source = report_time({"payload": payload, "created_at": job["created_at"]})
    revision = latest["revision"] + 1 if latest else 1
    evidence_json = json.dumps(result, ensure_ascii=False, allow_nan=False)

    # Phase A1: 冻结学习上下文
    # 查询 student_pk
    student_row = db.query_one(
        "SELECT id FROM students WHERE student_id = ? AND created_by = ?",
        (student_id, reviewed_by)
    )
    student_pk = student_row["id"] if student_row else None

    # 从 evidence 中提取上下文（如果 student_pk 存在）
    learning_context_json = None
    context_hash = None
    if student_pk:
        try:
            context_dict, ctx_hash = freeze_learning_context(
                student_pk=student_pk,
                project_id=project_id,
                evidence_json=result,
                subject_key=None,  # TODO: 从 project 或 payload 提取
                skill_namespace="v1",
                observed_at=observed_at,
                observed_at_precision="minute"
            )
            learning_context_json = json.dumps(context_dict, ensure_ascii=False)
            context_hash = ctx_hash
        except Exception:
            # 上下文冻结失败不应阻止审核流程
            pass

    cursor = db.execute("""INSERT INTO approved_report_revisions
        (job_id,revision,project_id,student_id,reviewed_by,reviewed_at,observed_at,time_source,
         evidence_json,payload_json,evidence_hash,source_result_hash,
         owner_user_id,student_pk,learning_context_json,context_hash) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (job_id, revision, project_id, student_id, reviewed_by, reviewed_at, observed_at, time_source,
         evidence_json, json.dumps(payload, ensure_ascii=False), evidence_hash, digest,
         reviewed_by, student_pk, learning_context_json, context_hash))
    if score_overrides:
        db.execute("UPDATE analysis_results SET result_json=? WHERE job_id=?", (evidence_json, job_id))
    return dict(db.query_one("SELECT * FROM approved_report_revisions WHERE revision_id=?", (cursor.lastrowid,)))
