"""Export frozen, owner-scoped learning evidence without modifying its database."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import hmac
import json
from pathlib import Path
import secrets
import sqlite3
import sys

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.domain.learning_evidence import canonical_payload_hash, graded_score, reference_source
from backend.application.learning_aggregation import evidence_rows, row_skills

EXPORT_VERSION = "frozen_learning_evaluation_v1"


def utc_time(value: str) -> str:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("evaluation times must include a timezone")
    return parsed.astimezone(timezone.utc).isoformat()


def export_database(database: Path, *, owner_user_id: int, student_ids: list[str] | None = None,
                    observed_from: str | None = None, observed_to: str | None = None,
                    available_through: str | None = None, pseudonym_key: str | None = None) -> dict:
    """Read immutable revisions only; optional secret makes pseudonyms reproducible.

    Every revision retains both observation time and review availability. No
    current analysis result is ever substituted for missing historical evidence.
    """
    database = Path(database).resolve()
    if not database.is_file():
        raise FileNotFoundError(database)
    if isinstance(owner_user_id, bool) or owner_user_id <= 0:
        raise ValueError("owner_user_id must be positive")
    start = utc_time(observed_from) if observed_from else None
    end = utc_time(observed_to) if observed_to else None
    cutoff = utc_time(available_through) if available_through else None
    if start and end and start > end:
        raise ValueError("observed_from must not exceed observed_to")
    secret = (pseudonym_key or secrets.token_hex(32)).encode()

    def opaque(kind, *parts):
        message = json.dumps([owner_user_id, kind, *parts], separators=(",", ":")).encode()
        return hmac.new(secret, message, hashlib.sha256).hexdigest()

    excluded = Counter()
    observations, reliability, manifests = [], [], []
    connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA query_only=ON")
        connection.execute("BEGIN")
        scope, params = "j.created_by=?", [owner_user_id]
        if student_ids:
            scope += " AND j.student_id IN (" + ",".join("?" for _ in student_ids) + ")"
            params.extend(student_ids)
        exists = connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='approved_report_revisions'").fetchone()
        if not exists:
            excluded["legacy_without_frozen_revision"] = connection.execute(
                f"SELECT COUNT(*) FROM analysis_jobs j WHERE {scope} AND j.status='succeeded'", params).fetchone()[0]
            rows = []
        else:
            excluded["legacy_without_frozen_revision"] = connection.execute(
                f"SELECT COUNT(*) FROM analysis_jobs j WHERE {scope} AND j.status='succeeded' "
                "AND NOT EXISTS(SELECT 1 FROM approved_report_revisions r WHERE r.job_id=j.job_id)", params).fetchone()[0]
            rows = connection.execute(
                f"SELECT r.* FROM approved_report_revisions r JOIN analysis_jobs j ON j.job_id=r.job_id WHERE {scope} "
                "AND r.reviewed_by=j.created_by AND r.student_id=j.student_id ORDER BY r.reviewed_at,r.revision_id", params)
        for row in rows:
            try:
                observed, available = utc_time(row["observed_at"]), utc_time(row["reviewed_at"])
                if (start and observed < start) or (end and observed > end) or (cutoff and available > cutoff):
                    excluded["outside_time_scope"] += 1
                    continue
                report = json.loads(row["evidence_json"])
                payload = json.loads(row["payload_json"])
                if not isinstance(report, dict) or not isinstance(payload, dict):
                    raise ValueError("invalid frozen body")
                answers = report.get("answer_trace_display") or report.get("answer_trace") or []
                if not isinstance(answers, list):
                    raise ValueError("invalid answer collection")
            except (TypeError, ValueError, KeyError):
                excluded["invalid_frozen_revision"] += 1
                continue
            manifest = {"student_key": opaque("student", row["student_id"]),
                        "assessment_key": opaque("assessment", row["project_id"] or row["job_id"]),
                        "revision_key": opaque("revision", row["revision_id"]), "revision": row["revision"],
                        "revision_sequence": row["revision_id"],
                        "prediction_time": observed, "available_at": available}
            manifests.append(manifest)
            raw_answers = {(str(a.get("question_id") or ""), str(a.get("sub_question_id") or "")): a
                           for a in evidence_rows({"answer_trace": report.get("answer_trace")})}
            question_rows = payload.get("_paper_questions")
            questions = {str(q.get("question_id")): q for q in question_rows if isinstance(q, dict)} if isinstance(question_rows, list) else {}
            seen = set()
            for visible_answer in evidence_rows({"answer_trace": answers}):
                if not isinstance(visible_answer, dict):
                    excluded["invalid_answer"] += 1
                    continue
                identity = (str(visible_answer.get("question_id") or ""), str(visible_answer.get("sub_question_id") or ""))
                if identity in seen:
                    continue
                seen.add(identity)
                answer = {**raw_answers.get(identity, {}), **visible_answer}
                try:
                    measurement = graded_score(answer)
                except ValueError:
                    measurement = None
                if measurement is None or not identity[0] or answer.get("_conflicting_duplicate"):
                    excluded["missing_ungradable_or_invalid"] += 1
                    continue
                question = questions.get(identity[0], {})
                skills = row_skills(answer) or row_skills(question)
                correctness = answer.get("correctness") if isinstance(answer.get("correctness"), dict) else {}
                item = {"student_key": opaque("student", row["student_id"]),
                        "assessment_key": opaque("assessment", row["project_id"] or row["job_id"]),
                        "attempt_key": opaque("attempt", row["student_id"], row["project_id"] or row["job_id"], *identity),
                        "revision": row["revision"], "revision_sequence": row["revision_id"],
                        "revision_key": opaque("revision", row["revision_id"]),
                        "prediction_time": observed, "available_at": available, "time_source": row["time_source"],
                        "skills": skills, "reference_source": reference_source(correctness),
                        "skill_weights": answer.get("skill_weights"), "binary": answer.get("score") is None,
                        "score": measurement[0], "max_score": measurement[1],
                        "ratio": measurement[2], "correct": measurement[2] == 1.0,
                        "label_source": "teacher_approved_report", "evidence_hash": row["evidence_hash"],
                        "source_result_hash": row["source_result_hash"]}
                observations.append(item)
                manual = answer.get("manual_review")
                candidate = answer.get("automatic_candidate") or answer.get("grading_candidates")
                if isinstance(manual, dict) and manual.get("review_status") == "approved" and manual.get("review_id"):
                    teacher = None
                    try:
                        teacher = graded_score({**manual, "grading_status": "graded", "review_required": False})
                        automatic = graded_score(candidate) if isinstance(candidate, dict) else None
                    except ValueError:
                        automatic = None
                    if teacher is not None:
                        reliability.append({"attempt_key": item["attempt_key"], "revision": item["revision"],
                                            "reference_source": item["reference_source"], "available_at": available,
                                            "teacher_ratio": teacher[2], "automatic_ratio": automatic[2] if automatic else None,
                                            "agrees": abs(automatic[2] - teacher[2]) <= 0.01 if automatic else None,
                                            "label_source": "manual_review_vs_frozen_automatic"})
    finally:
        connection.close()
    output = {"export_version": EXPORT_VERSION, "observations": observations, "assessment_revisions": manifests,
              "grading_reliability": reliability,
              "excluded": dict(excluded), "scope": {"student_count": len({r["student_key"] for r in observations}),
              "observed_from": start, "observed_to": end, "available_through": cutoff}}
    output["dataset_hash"] = canonical_payload_hash(output)
    return output


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--owner-user-id", type=int, required=True)
    parser.add_argument("--student-id", action="append", required=True)
    parser.add_argument("--observed-from", required=True)
    parser.add_argument("--observed-to", required=True)
    parser.add_argument("--available-through", required=True)
    parser.add_argument("--pseudonym-key-file", type=Path, help="Optional secret for reproducible pseudonyms; never included in output")
    args = parser.parse_args(argv)
    result = export_database(args.db, owner_user_id=args.owner_user_id, student_ids=args.student_id,
                             observed_from=args.observed_from, observed_to=args.observed_to,
                             available_through=args.available_through,
                             pseudonym_key=args.pseudonym_key_file.read_text(encoding="utf-8").strip() if args.pseudonym_key_file else None)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
