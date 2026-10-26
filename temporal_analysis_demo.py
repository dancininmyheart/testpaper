from __future__ import annotations

from typing import Any, Dict, List, Sequence

from backend.domain.mastery_events import utc_timestamp
from mastery_engine import EngineConfig, MasteryStore, ingest_event_records, ingest_records, positive_id, utc_now


DEFAULT_RECENT_LIMIT = 20
MAX_RECENT_LIMIT = 100


def _parse_records(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    records = payload.get("records")
    if not isinstance(records, list):
        raise ValueError("records is required and must be a list")
    if not records:
        raise ValueError("records must not be empty")

    normalized: List[Dict[str, Any]] = []
    for idx, item in enumerate(records):
        if not isinstance(item, dict):
            raise ValueError(f"records[{idx}] must be an object")
        normalized.append(item)
    return normalized


def _extract_single_student_id(records: Sequence[Dict[str, Any]]) -> str:
    student_ids: set[str] = set()
    for idx, record in enumerate(records):
        student_id = record.get("student_id")
        if not isinstance(student_id, str) or not student_id.strip():
            raise ValueError(f"records[{idx}].student_id is required")
        student_ids.add(student_id.strip())

    if len(student_ids) != 1:
        raise ValueError("records must contain exactly one student_id")
    return next(iter(student_ids))


def _parse_recent_limit(payload: Dict[str, Any]) -> int:
    raw = payload.get("recent_limit", DEFAULT_RECENT_LIMIT)
    if isinstance(raw, bool):
        raise ValueError("recent_limit must be an integer")
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("recent_limit must be an integer") from exc
    return max(1, min(MAX_RECENT_LIMIT, value))


def _level(mastery: float) -> str:
    if mastery >= 0.9:
        return "mastered"
    if mastery >= 0.75:
        return "high"
    if mastery >= 0.6:
        return "medium"
    if mastery >= 0.4:
        return "low"
    return "weak"


def _format_skills(rows: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    skills: List[Dict[str, Any]] = []
    for row in rows:
        mastery = float(row["mastery"])
        skills.append(
            {
                "skill_id": row["skill_id"],
                "mastery": round(mastery, 4),
                "level": _level(mastery),
                "last_update": row["last_update"],
                "uncertainty": row["uncertainty"],
            }
        )
    return skills


def _parse_event_query(payload: Dict[str, Any]) -> dict[str, Any]:
    if any(payload.get(key) is not None for key in ("data_version", "config_hash")):
        raise ValueError("temporal queries use the committed receipt version/config; use the read API for historical selection")
    at = payload.get("as_of")
    return {"as_of": utc_timestamp(at if at is not None else utc_now().isoformat(), "as_of")}


def run_temporal_demo(payload: Dict[str, Any], *, store: MasteryStore, student_pk: int,
                      actor_user_id: int | None = None, event_ledger_enabled: bool = False,
                      default_config: EngineConfig | None = None) -> Dict[str, Any]:
    """Run for an identity already verified by a trusted local caller.

    Database paths in payloads are intentionally ignored; ownership of the
    injected store remains with the caller.
    """
    if not isinstance(payload, dict):
        raise ValueError("payload must be a JSON object")

    records = _parse_records(payload)
    student_id = _extract_single_student_id(records)
    recent_limit = _parse_recent_limit(payload)
    student_pk = positive_id(student_pk, "student_pk")
    query = _parse_event_query(payload) if event_ledger_enabled else {}
    if event_ledger_enabled:
        actor_user_id = positive_id(actor_user_id, "actor_user_id")
    trusted_records = []
    for record in records:
        if "student_pk" in record and positive_id(record["student_pk"], "student_pk") != student_pk:
            raise ValueError("record conflicts with trusted student identity")
        trusted_records.append(dict(record, student_pk=student_pk))
    if event_ledger_enabled:
        from mastery_api import MasteryApiService
        ingest_result = ingest_event_records(store, trusted_records, default_config, actor_user_id=actor_user_id)
        api = MasteryApiService(store._db, owner_user_id=store.owner_user_id, event_ledger_enabled=True,
                               default_config=default_config)
        view = api.get_student_mastery(student_id, recent_limit, student_pk=student_pk, **query,
                                       data_version=ingest_result["data_version"], config_hash=ingest_result["config_hash"])
        return {**ingest_result, **view}
    ingest_result = ingest_records(store, trusted_records, default_config or EngineConfig())
    skills = _format_skills(store.list_student_mastery(student_pk))
    recent_changes = store.list_recent_changes(student_pk, limit=recent_limit)

    return {
        "student_id": student_id,
        "records_in": ingest_result["records_in"],
        "updates_applied": ingest_result["updates_applied"],
        "skills": skills,
        "recent_change_reasons": recent_changes,
    }
