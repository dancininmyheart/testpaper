"""Apply a teacher's explicit adjudication without discarding automatic evidence."""
from copy import deepcopy
from uuid import uuid4

from backend.domain.learning_evidence import graded_score


def apply_score_overrides(result: dict, overrides: list, *, reviewed_by: int, reviewed_at: str) -> dict:
    if not isinstance(overrides, list):
        raise ValueError("score_overrides must be an array")
    updated = deepcopy(result)
    patches = {}
    for item in overrides:
        if not isinstance(item, dict) or not str(item.get("question_id") or "").strip():
            raise ValueError("each score override requires question_id")
        key = str(item["question_id"]), str(item.get("sub_question_id") or "")
        if key in patches:
            raise ValueError("duplicate score override")
        score = graded_score({"grading_status": "graded", "score": item.get("score"), "max_score": item.get("max_score")})
        if score is None or item.get("score") is None or item.get("max_score") is None:
            raise ValueError("manual score requires score and max_score")
        patches[key] = {"review_status": "approved", "score": score[0], "max_score": score[1],
                        "is_correct": score[0] == score[1], "reviewed_by": reviewed_by,
                        "reviewed_at": reviewed_at, "review_id": str(uuid4())}
    found = set()

    def visit(rows, parent=None):
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            qid = str(parent or row.get("question_id") or "")
            sub = str(row.get("sub_question_id") or (row.get("question_id") if parent else "") or "")
            key = qid, sub
            if key in patches:
                receipt = patches[key]
                row.setdefault("automatic_candidate", {k: deepcopy(row.get(k)) for k in (
                    "score", "max_score", "is_correct", "correct", "grading_status", "grading_conflicts", "review_required")})
                row.update(score=receipt["score"], max_score=receipt["max_score"], is_correct=receipt["is_correct"],
                           correct=receipt["is_correct"], grading_status="graded", grading_source="teacher",
                           score_ratio=receipt["score"] / receipt["max_score"],
                           correctness="correct" if receipt["is_correct"] else "partially_correct" if receipt["score"] > 0 else "incorrect",
                           review_required=False, manual_review=dict(receipt))
                found.add(key)
            visit(row.get("sub_questions") or row.get("subquestions"), qid)

    visit(updated.get("answer_trace_display"))
    visit(updated.get("answer_trace"))
    if found != patches.keys():
        raise ValueError("score override question was not found in the report")
    return updated
