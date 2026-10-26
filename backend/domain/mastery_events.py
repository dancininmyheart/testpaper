"""Identity and version contracts for the independent mastery event ledger."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from backend.domain.learning_evidence import canonical_payload_hash, graded_score


MODEL_VERSION = "mastery_ema_v2"
HASH_VERSION = "mastery_event_v1"
DEFAULT_CONFIG = {"eta": 0.25, "decay_lambda_per_day": 0.008,
                  "source_weights": {"exam": 1.0, "practice": 0.75, "homework": 0.55},
                  "initial_mastery": 0.5}


class MasteryRevisionConflict(Exception):
    """A committed revision or its optimistic predecessor differs."""


def integer(value: Any, name: str, *, minimum: int = 1) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ValueError(f"{name} must be an integer >= {minimum}")
    try:
        number = int(value)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer >= {minimum}") from exc
    if number < minimum or number > 9223372036854775807:
        raise ValueError(f"{name} must be an integer in [{minimum}, 9223372036854775807]")
    return number


def utc_timestamp(value: Any, name: str = "occurred_at") -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be an ISO timestamp")
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{name} must be an ISO timestamp") from exc
    if dt.tzinfo is None:
        raise ValueError(f"{name} must include a timezone")
    # Fixed precision prevents lexical ordering from disagreeing with time.
    try:
        return dt.astimezone(timezone.utc).isoformat(timespec="microseconds")
    except OverflowError as exc:
        raise ValueError(f"{name} is outside supported UTC dates") from exc


def event_envelope(raw: dict[str, Any], owner_user_id: int) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("each event must be an object")
    owner = integer(owner_user_id, "owner_user_id")
    if "owner_user_id" in raw and integer(raw["owner_user_id"], "owner_user_id") != owner:
        raise ValueError("event owner conflicts with trusted scope")
    event_id = raw.get("event_id")
    if not isinstance(event_id, str) or not event_id.strip() or len(event_id) > 200:
        raise ValueError("a stable event_id is required (1-200 characters)")
    revision = integer(raw.get("revision", 1), "revision")
    expected = integer(raw.get("expected_revision", 0), "expected_revision", minimum=0)
    if expected != revision - 1:
        raise MasteryRevisionConflict("revision must follow expected_revision")
    state = raw.get("state", "active")
    if not isinstance(state, str) or state not in {"active", "void"}:
        raise ValueError("state must be active or void")
    student_id = raw.get("student_id")
    if not isinstance(student_id, str) or not student_id.strip():
        raise ValueError("student_id is required")
    try:
        scoring = graded_score(raw) if state == "active" else None
    except (TypeError, OverflowError) as exc:
        raise ValueError("invalid grading status or score") from exc
    if state == "active" and scoring is None:
        raise ValueError("active events require graded evidence; missing or ungradable is not a zero score")
    reason = raw.get("revision_reason", "")
    if not isinstance(reason, str):
        raise ValueError("revision_reason must be text")
    origin = raw.get("_origin")
    if origin is not None and not isinstance(origin, dict):
        raise ValueError("origin must be an object")
    return {"owner_user_id": owner, "student_pk": integer(raw.get("student_pk"), "student_pk"),
            "student_id": student_id.strip(), "event_id": event_id.strip(), "revision": revision,
            "expected_revision": expected, "state": state,
            "occurred_at": utc_timestamp(raw.get("occurred_at", raw.get("timestamp"))),
            "revision_reason": reason.strip(), "origin": origin, "scoring": scoring}


def config_hash(config: dict[str, Any]) -> str:
    return canonical_payload_hash({"algorithm_version": MODEL_VERSION, "config": config})
