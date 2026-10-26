"""Read-only, explicitly scoped audit of historical grading evidence.

Findings are review candidates, not corrected grades. No model or app is loaded.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sqlite3
import sys
from typing import Any

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.domain.learning_evidence import graded_score, reference_source
from demo.math_answer_comparison import compare_answers

AUDIT_VERSION = "learning_evidence_audit_v1"


def _legacy_math_key(value: Any) -> str:
    text = value if isinstance(value, str) else ""
    for character in "$ \n\r{}[]()\\":
        text = text.replace(character, "")
    return text.replace("sqrt", "√").replace("根号", "√").lower()


def audit_report(report: dict[str, Any]) -> list[dict[str, Any]]:
    findings = []
    references = {(item.get("question_id"), item.get("sub_question_id") or ""): item
                  for item in report.get("reference_answers", []) if isinstance(item, dict)}
    seen = set()
    diagnoses: Counter[str] = Counter()
    for field in ("answer_trace", "answer_trace_display"):
        values = report.get(field)
        if not isinstance(values, list):
            continue
        for answer in values:
            if not isinstance(answer, dict):
                continue
            identity = (answer.get("question_id"), answer.get("sub_question_id") or "")
            if identity in seen:
                continue
            seen.add(identity)
            reference = references.get(identity)
            correctness = answer.get("correctness") if isinstance(answer.get("correctness"), dict) else {}
            rules = []
            if reference:
                student = answer.get("student_answer_text") or answer.get("answer_text") or ""
                standard = reference.get("reference_final_answer") or reference.get("final_answer") or ""
                if (correctness.get("by_answer_key") is True or answer.get("is_correct") is True) and standard:
                    if _legacy_math_key(student) == _legacy_math_key(standard) and compare_answers(student, standard) != "equivalent":
                        rules.append(("legacy_math_collision", "suspected_grading_error"))
                actual_source = reference_source(reference)
                declared_source = correctness.get("reference_source") or report.get("answer_key_source")
                if actual_source in {"generated", "generated_fallback"} and declared_source in {"uploaded", "paper_project"}:
                    rules.append(("reference_origin_mismatch", "provenance_mismatch"))
                if not (reference.get("reference_content_hash") or reference.get("content_hash")):
                    rules.append(("reference_revision_unavailable", "insufficient_provenance"))
            if answer.get("grading_status") in {"missing", "ungradable"}:
                if answer.get("score") is not None or isinstance(answer.get("is_correct"), bool):
                    rules.append(("excluded_candidate_present", "requires_status_gate"))
            else:
                try:
                    measurement = graded_score(answer)
                except ValueError:
                    measurement = None
                if measurement is None:
                    rules.append(("grading_measurement_unavailable", "insufficient_evidence"))
            diagnosis = answer.get("error_analysis")
            if isinstance(diagnosis, dict) and diagnosis.get("error_type") in {"concept", "calculation", "reading", "strategy"}:
                diagnoses[diagnosis["error_type"]] += 1
            findings.extend({"question_id": identity[0], "sub_question_id": identity[1], "rule": rule,
                             "classification": classification} for rule, classification in rules)
    profile = report.get("student_profile")
    counts = profile.get("error_profile") if isinstance(profile, dict) else None
    if isinstance(counts, dict) and any(isinstance(counts.get(kind), (int, float)) and counts[kind] < count for kind, count in diagnoses.items()):
        findings.append({"question_id": None, "sub_question_id": "", "rule": "diagnosis_count_disagreement", "classification": "suspected_diagnosis_mismatch"})
    return findings


def audit_database(database: Path, *, owner_user_id: int, student_ids: list[str] | None = None) -> dict[str, Any]:
    if isinstance(owner_user_id, bool) or not isinstance(owner_user_id, int) or owner_user_id <= 0:
        raise ValueError("owner_user_id must be a positive integer")
    path = Path(database).resolve()
    if not path.is_file():
        raise FileNotFoundError(path)
    parameters: list[Any] = [owner_user_id]
    sql = """SELECT j.job_id,j.student_id,r.result_json FROM analysis_jobs j
             JOIN analysis_results r ON r.job_id=j.job_id WHERE j.created_by=?"""
    if student_ids:
        selected = sorted(set(str(item).strip() for item in student_ids if str(item).strip()))
        if not selected:
            raise ValueError("student scope is empty")
        sql += " AND j.student_id IN (" + ",".join("?" for _ in selected) + ")"
        parameters.extend(selected)
    sql += " ORDER BY j.created_at,j.job_id"
    findings, scanned = [], 0
    connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA query_only=ON")
        connection.execute("BEGIN")
        for row in connection.execute(sql, parameters):
            scanned += 1
            try:
                report = json.loads(row["result_json"])
                if not isinstance(report, dict):
                    raise ValueError("report is not an object")
                items = audit_report(report)
            except (ValueError, TypeError):
                items = [{"question_id": None, "sub_question_id": "", "rule": "invalid_report_payload", "classification": "invalid_structure"}]
            findings.extend({"job_id": row["job_id"], "student_id": row["student_id"], **item} for item in items)
    finally:
        connection.close()
    return {"audit_version": AUDIT_VERSION, "read_only": True, "owner_user_id": owner_user_id,
            "records_scanned": scanned, "findings": findings}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--owner-user-id", required=True, type=int)
    parser.add_argument("--student-id", action="append")
    args = parser.parse_args()
    result = audit_database(args.db, owner_user_id=args.owner_user_id, student_ids=args.student_id)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
