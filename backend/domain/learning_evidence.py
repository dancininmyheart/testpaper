"""Pure evidence validation shared by reporting and the mastery engine."""
from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timezone
from collections.abc import Mapping
from typing import Any


GRADING_STATUSES = frozenset({"graded", "missing", "ungradable"})
REFERENCE_SOURCES = frozenset({"uploaded", "generated", "generated_fallback", "missing", "legacy_unknown"})
EVIDENCE_SCHEMA_VERSION = "learning_evidence_v1"


def _number(value: Any) -> float:
    if isinstance(value, bool):
        raise ValueError("a score must be a finite number, not a boolean")
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("a score must be a finite number") from exc
    if not math.isfinite(result):
        raise ValueError("a score must be finite")
    return result


def graded_score(record: Mapping[str, Any]) -> tuple[float, float, float] | None:
    """Return (score, maximum, ratio), or None for a non-observation.

    Explicit scores win over binary correctness so partial credit is preserved.
    A declared graded record must contain a valid score or explicit boolean.
    Candidate numbers on missing/ungradable records never become observations.
    """
    status = record.get("grading_status")
    if status is not None and (not isinstance(status, str) or status not in GRADING_STATUSES):
        raise ValueError("invalid grading_status")
    if status in {"missing", "ungradable"} or record.get("review_required") is True:
        return None
    score, maximum = record.get("score"), record.get("max_score")
    if score is not None and maximum is not None:
        score, maximum = _number(score), _number(maximum)
        if maximum <= 0 or not 0 <= score <= maximum:
            raise ValueError("score must satisfy 0 <= score <= max_score and max_score > 0")
        return score, maximum, score / maximum
    # Do not reinterpret an incomplete scored rubric as a binary observation.
    if score is None and maximum is None:
        correct = record.get("correct", record.get("is_correct"))
        if isinstance(correct, bool):
            return float(correct), 1.0, float(correct)
    if status == "graded":
        raise ValueError("graded evidence requires a valid score or explicit correctness")
    return None


def reference_source(record: Mapping[str, Any], default: str = "legacy_unknown") -> str:
    value = record.get("reference_source") or record.get("source") or default
    if not isinstance(value, str):
        return "legacy_unknown"
    if value in {"none", "missing"}:
        return "missing"
    return str(value) if isinstance(value, str) and value in REFERENCE_SOURCES else "legacy_unknown"


def canonical_payload_hash(payload: Any) -> str:
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def reference_content_hash(record: Mapping[str, Any]) -> str:
    """Hash answer identity, semantic content and origin, never review metadata."""
    return canonical_payload_hash({
        "question_id": str(record.get("question_id") or ""),
        "sub_question_id": str(record.get("sub_question_id") or ""),
        "answer_text": str(record.get("answer_text") or record.get("reference_answer_text") or ""),
        "final_answer": str(record.get("final_answer") or record.get("reference_final_answer") or ""),
        "steps": record.get("steps") or record.get("reference_steps") or [],
        "analysis": str(record.get("analysis") or ""),
        "source": reference_source(record),
    })


def timestamp(value: Any, *, require_timezone: bool = False) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if require_timezone and parsed.tzinfo is None:
            return None
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None


def report_time(report: dict) -> tuple[str, str]:
    payload = report.get("payload") or {}
    for value, source in ((report.get("observed_at"), report.get("time_source") or "assessment"),
                          (payload.get("assessment_time"), "assessment"),
                          (payload.get("submission_time"), "submission"),
                          (report.get("created_at"), "legacy_created_at")):
        parsed = timestamp(value)
        if parsed:
            return parsed.isoformat(), source
    return "", "unknown"
