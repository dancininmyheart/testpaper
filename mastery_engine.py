from __future__ import annotations

import argparse
import json
import math
import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from backend.domain.learning_evidence import canonical_payload_hash
from backend.domain.mastery_events import (
    HASH_VERSION, MODEL_VERSION, MasteryRevisionConflict, config_hash, event_envelope,
)
from backend.infrastructure.repositories.mastery_evidence import (
    MasteryEvidenceRepository, mastery_event_migration,
)


ALLOWED_SOURCE_TYPES = {"exam", "practice", "homework"}
ALLOWED_ERROR_TYPES = {"concept", "calculation", "reading", "strategy", "unknown"}


@dataclass(frozen=True)
class EngineConfig:
    eta: float = 0.25
    decay_lambda_per_day: float = 0.008
    source_weights: Dict[str, float] = None  # type: ignore[assignment]
    initial_mastery: float = 0.5

    def __post_init__(self) -> None:
        if self.source_weights is None:
            object.__setattr__(
                self,
                "source_weights",
                {"exam": 1.0, "practice": 0.75, "homework": 0.55},
            )


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def parse_time(value: Any) -> datetime:
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
    else:
        raise ValueError("invalid timestamp")
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    if not math.isfinite(value):
        raise ValueError("numeric values must be finite")
    return max(low, min(high, value))


def positive_id(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ValueError(f"{field} must be a positive integer")
    try:
        result = int(value)
    except ValueError as exc:
        raise ValueError(f"{field} must be a positive integer") from exc
    if result <= 0:
        raise ValueError(f"{field} must be a positive integer")
    return result


def parse_score_ratio(record: Dict[str, Any]) -> float:
    score = record.get("score")
    max_score = record.get("max_score")
    if score is not None and max_score is not None:
        numerator = finite_number(score)
        denominator = finite_number(max_score)
        if denominator <= 0:
            raise ValueError("max_score must be positive")
        return clamp(numerator / denominator)
    correct = record.get("correct")
    if isinstance(correct, bool):
        return 1.0 if correct else 0.0
    is_correct = record.get("is_correct")
    if isinstance(is_correct, bool):
        return 1.0 if is_correct else 0.0
    return 0.0


def finite_number(value: Any) -> float:
    try:
        result = float(value)
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError("invalid numeric value") from exc
    if not math.isfinite(result):
        raise ValueError("numeric values must be finite")
    return result


def ensure_list_str(value: Any) -> List[str]:
    if not isinstance(value, list):
        return []
    return [v for v in value if isinstance(v, str) and v.strip()]


def validate_evidence(evidence: Dict[str, Any]) -> Dict[str, Any]:
    skill_tags = ensure_list_str(evidence.get("skill_tags"))
    error_type = evidence.get("error_type", "unknown")
    if error_type not in ALLOWED_ERROR_TYPES:
        error_type = "unknown"
    method_correctness = clamp(finite_number(evidence.get("method_correctness", 0.5)))
    solution_completeness = clamp(finite_number(evidence.get("solution_completeness", 0.5)))
    confidence = clamp(finite_number(evidence.get("confidence", 0.6)))
    notes = evidence.get("notes", "")
    return {
        "skill_tags": skill_tags,
        "error_type": error_type,
        "method_correctness": method_correctness,
        "solution_completeness": solution_completeness,
        "confidence": confidence,
        "notes": notes if isinstance(notes, str) else "",
    }


def heuristic_evidence(record: Dict[str, Any]) -> Dict[str, Any]:
    y = parse_score_ratio(record)
    if y >= 0.95:
        error_type = "unknown"
    elif y >= 0.7:
        error_type = "calculation"
    elif y >= 0.4:
        error_type = "concept"
    else:
        error_type = "reading"
    skill_tags = ensure_list_str(record.get("skill_tags"))
    if not skill_tags:
        skill_tags = ensure_list_str(record.get("knowledge_points"))
    return {
        "skill_tags": skill_tags,
        "error_type": error_type,
        "method_correctness": clamp(y),
        "solution_completeness": clamp(0.35 + 0.65 * y),
        "confidence": 0.75,
        "notes": "heuristic_diagnosis",
    }


def normalize_record(raw: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("each record must be an object")
    required = ["student_id", "timestamp", "problem_id", "source_type"]
    missing = [k for k in required if k not in raw]
    if missing:
        raise ValueError(f"missing required fields: {missing}")

    student_pk = positive_id(raw.get("student_pk"), "student_pk")
    for field in ("student_id", "problem_id"):
        if not isinstance(raw[field], str) or not raw[field].strip():
            raise ValueError(f"{field} must be a non-empty string")

    source_type = str(raw["source_type"]).strip().lower()
    if source_type not in ALLOWED_SOURCE_TYPES:
        raise ValueError(f"invalid source_type: {source_type}")

    record = {
        "student_pk": student_pk,
        "student_id": str(raw["student_id"]).strip(),
        "timestamp": parse_time(raw["timestamp"]).isoformat(),
        "problem_id": str(raw["problem_id"]).strip(),
        "problem_text": raw.get("problem_text"),
        "student_answer": raw.get("student_answer"),
        "score": raw.get("score"),
        "max_score": raw.get("max_score"),
        "correct": raw.get("correct", raw.get("is_correct")),
        "source_type": source_type,
        "source_id": str(raw.get("source_id") or raw.get("paper_id") or "unknown"),
        "skill_id": raw.get("skill_id"),
    }
    evidence = raw.get("evidence")
    if isinstance(evidence, dict):
        record["evidence"] = validate_evidence(evidence)
    else:
        record["evidence"] = validate_evidence(heuristic_evidence(raw))
    # Validate scores before opening the batch transaction, including records
    # whose caller supplied evidence and therefore skipped heuristic_evidence.
    parse_score_ratio(record)
    return record


def _mastery_schema_migration(db: Any) -> None:
    """Create the mastery/evidence/knowledge_graph schema.

    Registered as a migration on the mastery Database instance so that schema
    creation flows through the same versioned pipeline as app.db.
    """
    db.conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS student_mastery (
            student_id TEXT NOT NULL,
            skill_id TEXT NOT NULL,
            mastery REAL NOT NULL,
            last_update TEXT NOT NULL,
            uncertainty REAL,
            PRIMARY KEY (student_id, skill_id)
        );

        CREATE TABLE IF NOT EXISTS evidence_chain (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id TEXT NOT NULL,
            event_time TEXT NOT NULL,
            source_type TEXT NOT NULL,
            source_id TEXT NOT NULL,
            problem_id TEXT NOT NULL,
            skill_id TEXT NOT NULL,
            score_ratio REAL NOT NULL,
            s_before REAL NOT NULL,
            s_after REAL NOT NULL,
            evidence_json TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS knowledge_graph (
            skill_id_from TEXT NOT NULL,
            skill_id_to TEXT NOT NULL,
            confidence REAL NOT NULL,
            source TEXT NOT NULL,
            PRIMARY KEY (skill_id_from, skill_id_to)
        );

        CREATE INDEX IF NOT EXISTS idx_evidence_student_time
        ON evidence_chain (student_id, event_time);

        CREATE INDEX IF NOT EXISTS idx_evidence_source
        ON evidence_chain (source_id, source_type);
        """
    )


def _mastery_scope_migration(db: Any) -> None:
    """Quarantine unscoped history; never infer a teacher from a school code."""
    columns = {row[1] for row in db.conn.execute("PRAGMA table_info(student_mastery)")}
    if "owner_user_id" in columns:
        return
    with db.transaction():
        db.execute("ALTER TABLE student_mastery RENAME TO legacy_student_mastery")
        db.execute("ALTER TABLE evidence_chain RENAME TO legacy_evidence_chain")
        db.execute("""CREATE TABLE student_mastery (
            owner_user_id INTEGER NOT NULL CHECK(owner_user_id > 0),
            student_pk INTEGER NOT NULL CHECK(student_pk > 0),
            student_id TEXT NOT NULL,
            skill_id TEXT NOT NULL,
            mastery REAL NOT NULL,
            last_update TEXT NOT NULL,
            uncertainty REAL,
            PRIMARY KEY(owner_user_id, student_pk, skill_id)
        )""")
        db.execute("""CREATE TABLE evidence_chain (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            owner_user_id INTEGER NOT NULL CHECK(owner_user_id > 0),
            student_pk INTEGER NOT NULL CHECK(student_pk > 0),
            student_id TEXT NOT NULL,
            event_time TEXT NOT NULL,
            source_type TEXT NOT NULL,
            source_id TEXT NOT NULL,
            problem_id TEXT NOT NULL,
            skill_id TEXT NOT NULL,
            score_ratio REAL NOT NULL,
            s_before REAL NOT NULL,
            s_after REAL NOT NULL,
            evidence_json TEXT NOT NULL
        )""")
        db.execute("CREATE INDEX idx_scoped_evidence_student_time ON evidence_chain(owner_user_id, student_pk, event_time)")
        db.execute("CREATE INDEX idx_scoped_evidence_source ON evidence_chain(owner_user_id, source_type, source_id)")


MASTERY_MIGRATIONS = [_mastery_schema_migration, _mastery_scope_migration, mastery_event_migration]


class MasteryStore:
    """Persistence adapter for the mastery engine.

    Now backed by a :class:`Database` instance (shared WAL + migration
    pipeline) instead of opening its own SQLite connection. The ``db_path``
    form is kept for the CLI entrypoint and tests that don't need the shared
    pipeline; it builds a one-off Database with the mastery migration attached.
    """

    def __init__(self, db: Any, *, owner_user_id: int):
        self.owner_user_id = positive_id(owner_user_id, "owner_user_id")
        if isinstance(db, Path):
            # Legacy one-shot construction: build a Database with the mastery
            # migration and own it exclusively.
            from backend.infrastructure.db import Database

            self._db = Database(db, migrations=MASTERY_MIGRATIONS)
            self._owner = True
        else:
            self._db = db
            self._owner = False

    @property
    def conn(self) -> sqlite3.Connection:
        return self._db.conn

    def close(self) -> None:
        if self._owner:
            self._db.close()

    def get_mastery(self, student_pk: int, skill_id: str) -> Optional[sqlite3.Row]:
        return self._db.query_one(
            """
            SELECT student_id, skill_id, mastery, last_update, uncertainty
            FROM student_mastery
            WHERE owner_user_id = ? AND student_pk = ? AND skill_id = ?
            """,
            (self.owner_user_id, positive_id(student_pk, "student_pk"), skill_id),
        )

    def upsert_mastery(
        self,
        student_pk: int,
        skill_id: str,
        mastery: float,
        last_update: str,
        uncertainty: Optional[float],
        *,
        student_id: str,
    ) -> None:
        self._db.execute(
            """
            INSERT INTO student_mastery (owner_user_id, student_pk, student_id, skill_id, mastery, last_update, uncertainty)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(owner_user_id, student_pk, skill_id) DO UPDATE SET
              mastery = excluded.mastery,
              last_update = excluded.last_update,
              uncertainty = excluded.uncertainty
            """,
            (self.owner_user_id, positive_id(student_pk, "student_pk"), student_id, skill_id, mastery, last_update, uncertainty),
        )

    def add_evidence(
        self,
        student_pk: int,
        student_id: str,
        event_time: str,
        source_type: str,
        source_id: str,
        problem_id: str,
        skill_id: str,
        score_ratio: float,
        s_before: float,
        s_after: float,
        evidence_json: Dict[str, Any],
    ) -> None:
        self._db.execute(
            """
            INSERT INTO evidence_chain (
              owner_user_id, student_pk, student_id, event_time, source_type, source_id, problem_id, skill_id,
              score_ratio, s_before, s_after, evidence_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                self.owner_user_id,
                positive_id(student_pk, "student_pk"),
                student_id,
                event_time,
                source_type,
                source_id,
                problem_id,
                skill_id,
                score_ratio,
                s_before,
                s_after,
                json.dumps(evidence_json, ensure_ascii=False),
            ),
        )

    def commit(self) -> None:
        # Auto-committing via Database.execute; kept for backward compatibility
        # with callers that explicitly flush after a batch.
        pass

    def list_student_mastery(self, student_pk: int) -> List[Dict[str, Any]]:
        rows = self._db.query_all(
            """
            SELECT skill_id, mastery, last_update, uncertainty
            FROM student_mastery
            WHERE owner_user_id = ? AND student_pk = ?
            ORDER BY mastery ASC
            """,
            (self.owner_user_id, positive_id(student_pk, "student_pk"))
        )
        return [dict(r) for r in rows]

    def list_recent_changes(self, student_pk: int, limit: int = 20) -> List[Dict[str, Any]]:
        rows = self._db.query_all(
            """
            SELECT event_time, source_type, source_id, problem_id, skill_id, score_ratio, s_before, s_after, evidence_json
            FROM evidence_chain
            WHERE owner_user_id = ? AND student_pk = ?
            ORDER BY event_time DESC, id DESC
            LIMIT ?
            """,
            (self.owner_user_id, positive_id(student_pk, "student_pk"), limit),
        )
        result = [dict(r) for r in rows]
        for row in result:
            row["evidence"] = json.loads(row.pop("evidence_json"))
        return result

    def list_student_evidence_between(self, student_pk: int, start: str, end: str) -> List[Dict[str, Any]]:
        rows = self._db.query_all(
            """
            SELECT event_time, source_type, source_id, problem_id, skill_id, score_ratio, s_before, s_after, evidence_json
            FROM evidence_chain
            WHERE owner_user_id = ? AND student_pk = ? AND event_time >= ? AND event_time <= ?
            ORDER BY event_time ASC, id ASC
            """,
            (self.owner_user_id, positive_id(student_pk, "student_pk"), start, end),
        )
        result = [dict(r) for r in rows]
        for row in result:
            row["evidence"] = json.loads(row.pop("evidence_json"))
        return result

    def list_exam_analysis(self, source_id: str) -> List[Dict[str, Any]]:
        rows = self._db.query_all(
            """
            SELECT problem_id, skill_id, source_type, score_ratio, evidence_json, COUNT(*) AS n
            FROM evidence_chain
            WHERE owner_user_id = ? AND source_type = 'exam' AND source_id = ?
            GROUP BY problem_id, skill_id, source_type, score_ratio, evidence_json
            ORDER BY problem_id, skill_id
            """,
            (self.owner_user_id, source_id)
        )
        result = [dict(r) for r in rows]
        for row in result:
            row["evidence"] = json.loads(row.pop("evidence_json"))
        return result


def decayed_mastery(prev_mastery: float, last_update: datetime, now_time: datetime, lam: float) -> float:
    delta_days = max(0.0, (now_time - last_update).total_seconds() / 86400.0)
    return clamp(prev_mastery * math.exp(-lam * delta_days))


def update_student_skill(
    s_before: float,
    y: float,
    source_weight: float,
    evidence: Dict[str, Any],
    eta: float,
) -> float:
    r = source_weight * evidence["confidence"] * (0.5 + 0.5 * evidence["method_correctness"])
    return clamp(s_before + eta * r * (y - s_before))


def ingest_records(
    store: MasteryStore,
    records: Sequence[Dict[str, Any]],
    config: Optional[EngineConfig] = None,
) -> Dict[str, Any]:
    cfg = config or EngineConfig()
    for record in records:
        if isinstance(record, dict) and "owner_user_id" in record:
            if positive_id(record["owner_user_id"], "owner_user_id") != store.owner_user_id:
                raise ValueError("record owner conflicts with trusted store scope")
    normalized = [normalize_record(r) for r in records]
    normalized.sort(key=lambda r: r["timestamp"])
    with store._db.transaction():
        if store._db.query_one("SELECT name FROM sqlite_master WHERE type='table' AND name='mastery_event_revisions'"):
            if store._db.query_one("SELECT 1 FROM mastery_event_revisions WHERE owner_user_id=? LIMIT 1", (store.owner_user_id,)):
                raise ValueError("scoped v1 writes are disabled after this owner has event ledger history")
        applied = _apply_records(store, normalized, cfg)
    return {"records_in": len(records), "updates_applied": applied}


def _apply_records(store: MasteryStore, normalized: Sequence[Dict[str, Any]], cfg: EngineConfig) -> int:
    applied = 0
    for record in normalized:
        student_id = record["student_id"]
        student_pk = record["student_pk"]
        source_type = record["source_type"]
        source_weight = cfg.source_weights.get(source_type, 0.5)
        y = parse_score_ratio(record)
        event_time = parse_time(record["timestamp"])
        evidence = record["evidence"]
        skill_tags = evidence["skill_tags"]
        if not skill_tags and isinstance(record.get("skill_id"), str):
            skill_tags = [record["skill_id"]]
        if not skill_tags:
            continue

        for skill_id in dict.fromkeys(skill_tags):
            current = store.get_mastery(student_pk, skill_id)
            if current:
                prev_mastery = float(current["mastery"])
                last_update = parse_time(current["last_update"])
                s_before = decayed_mastery(prev_mastery, last_update, event_time, cfg.decay_lambda_per_day)
            else:
                s_before = cfg.initial_mastery
            s_after = update_student_skill(s_before, y, source_weight, evidence, cfg.eta)
            uncertainty = round(1.0 - evidence["confidence"], 4)
            store.upsert_mastery(student_pk, skill_id, round(s_after, 6), event_time.isoformat(), uncertainty,
                                 student_id=student_id)
            store.add_evidence(
                student_pk=student_pk,
                student_id=student_id,
                event_time=event_time.isoformat(),
                source_type=source_type,
                source_id=record["source_id"],
                problem_id=record["problem_id"],
                skill_id=skill_id,
                score_ratio=round(y, 6),
                s_before=round(s_before, 6),
                s_after=round(s_after, 6),
                evidence_json=evidence,
            )
            applied += 1
    return applied


def _load_json_records(path: Path) -> List[Dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        items = payload.get("records")
        if isinstance(items, list):
            return items
    raise ValueError("input must be list[dict] or {\"records\": [...]}")


def engine_config_payload(config: EngineConfig) -> dict[str, Any]:
    payload = {"eta": finite_number(config.eta), "decay_lambda_per_day": finite_number(config.decay_lambda_per_day),
               "initial_mastery": finite_number(config.initial_mastery),
               "source_weights": {key: finite_number(value) for key, value in config.source_weights.items()}}
    if not 0 <= payload["eta"] <= 1 or not 0 <= payload["initial_mastery"] <= 1 or payload["decay_lambda_per_day"] < 0:
        raise ValueError("invalid mastery model parameters")
    if set(payload["source_weights"]) != ALLOWED_SOURCE_TYPES or any(not 0 <= value <= 1 for value in payload["source_weights"].values()):
        raise ValueError("source_weights must provide each known source with a value in [0,1]")
    return payload


def register_engine_config(db: Any, config: EngineConfig) -> str:
    payload = engine_config_payload(config)
    digest = config_hash(payload)
    db.execute("INSERT OR IGNORE INTO mastery_model_configs VALUES (?, ?, ?)",
               (digest, MODEL_VERSION, json.dumps(payload, sort_keys=True, allow_nan=False)))
    return digest


def normalize_event_record(raw: dict[str, Any], *, owner_user_id: int) -> dict[str, Any]:
    envelope = event_envelope(raw, owner_user_id)
    scoring = envelope.pop("scoring")
    if envelope["state"] == "active":
        score, maximum, _ = scoring
        record = normalize_record(dict(raw, timestamp=envelope["occurred_at"], score=score, max_score=maximum))
        skills = record["evidence"]["skill_tags"]
        if not skills and isinstance(raw.get("skill_id"), str) and raw["skill_id"].strip():
            skills = [raw["skill_id"]]
        if not skills:
            raise ValueError("active events require at least one skill")
        record["evidence"]["skill_tags"] = sorted({skill.strip() for skill in skills})
        # Identifiers and raw answers not used by the model remain provenance,
        # rather than silently changing between a write and its retry.
        record["provenance"] = raw.get("provenance", {})
        for key in ("attempt_id", "assessment_id", "sub_question_id", "time_source", "reference_source"):
            if key in raw:
                record[key] = raw[key]
    else:
        record = None
    payload = dict(envelope, record=record)
    return dict(envelope, normalized_payload=json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False),
                payload_hash=canonical_payload_hash(payload), hash_version=HASH_VERSION)


def replay_event_rows(rows: Sequence[dict[str, Any]], config: EngineConfig, *, as_of: str | None = None) -> tuple[dict, list]:
    """Pure full replay. No rounding of intermediate states or wall-clock reads."""
    states: dict[tuple[int, str], dict[str, Any]] = {}
    evidence_rows = []
    for row in sorted(rows, key=lambda item: (item["occurred_at"], item["event_id"], item["student_pk"])):
        if row["state"] != "active" or (as_of is not None and row["occurred_at"] > as_of):
            continue
        payload = json.loads(row["normalized_payload"])
        record = payload["record"]
        event_time = parse_time(row["occurred_at"])
        evidence = record["evidence"]
        ratio = parse_score_ratio(record)
        for skill in evidence["skill_tags"]:
            key = (row["student_pk"], skill)
            previous = states.get(key)
            before = decayed_mastery(previous["recorded_mastery"], parse_time(previous["last_observed_at"]), event_time,
                                     config.decay_lambda_per_day) if previous else config.initial_mastery
            after = update_student_skill(before, ratio, config.source_weights[record["source_type"]], evidence, config.eta)
            states[key] = {"student_pk": key[0], "skill_id": skill, "recorded_mastery": after,
                           "last_observed_at": row["occurred_at"], "observation_count": (previous["observation_count"] if previous else 0) + 1}
            evidence_rows.append({"student_pk": key[0], "event_id": row["event_id"], "revision": row["revision"],
                                  "skill_id": skill, "occurred_at": row["occurred_at"], "source_type": record["source_type"],
                                  "source_id": record["source_id"], "problem_id": record["problem_id"], "score_ratio": ratio,
                                  "s_before": before, "s_after": after, "evidence": evidence,
                                  "observation_kind": "legacy_skill_row" if payload.get("origin") else "attempt"})
    return states, evidence_rows


def _publish_event_projection(store: MasteryStore, *, student_pk: int, data_version: int,
                              config: EngineConfig, digest: str) -> None:
    repo = MasteryEvidenceRepository(store._db, owner_user_id=store.owner_user_id)
    states, evidence_rows = replay_event_rows(repo.effective_events(data_version=data_version, student_pk=student_pk), config)
    store._db.execute("DELETE FROM mastery_skill_state_v2 WHERE owner_user_id=? AND student_pk=?", (store.owner_user_id, student_pk))
    store._db.execute("DELETE FROM mastery_evidence_projection_v2 WHERE owner_user_id=? AND student_pk=?", (store.owner_user_id, student_pk))
    for state in states.values():
        store._db.execute("INSERT INTO mastery_skill_state_v2 VALUES (?,?,?,?,?,?,?,?,?)",
                          (store.owner_user_id, student_pk, state["skill_id"], round(state["recorded_mastery"], 6),
                           state["last_observed_at"], state["observation_count"], MODEL_VERSION, digest, data_version))
    for row in evidence_rows:
        store._db.execute("INSERT INTO mastery_evidence_projection_v2 VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          (store.owner_user_id, student_pk, row["event_id"], row["revision"], row["skill_id"], row["occurred_at"],
                           row["source_type"], row["source_id"], row["problem_id"], round(row["score_ratio"], 6),
                           round(row["s_before"], 6), round(row["s_after"], 6), json.dumps(row["evidence"], ensure_ascii=False),
                           row["observation_kind"], MODEL_VERSION, digest, data_version))


def ingest_event_records(store: MasteryStore, records: Sequence[dict[str, Any]], config: EngineConfig | None = None,
                         *, actor_user_id: int) -> dict[str, Any]:
    if not records:
        raise ValueError("records must not be empty")
    normalized = [normalize_event_record(record, owner_user_id=store.owner_user_id) for record in records]
    cfg = config or EngineConfig()
    engine_config_payload(cfg)
    repo = MasteryEvidenceRepository(store._db, owner_user_id=store.owner_user_id)
    with store._db.transaction():
        if store._db._transaction_depth != 1:
            raise RuntimeError("event ingestion must own its commit boundary")
        digest = register_engine_config(store._db, cfg)
        result = repo.append_revisions(normalized, actor_user_id=actor_user_id)
        affected = result.pop("affected_students")
        for student_pk in affected:
            _publish_event_projection(store, student_pk=student_pk, data_version=result["data_version"], config=cfg, digest=digest)
        result.update(student_states_rebuilt=len(affected), model_version=MODEL_VERSION, config_hash=digest)
    return result


def apply_trusted_scope_mapping(records: Sequence[Dict[str, Any]], path: Path, *, event_ledger_enabled: bool = False) -> tuple[int, List[Dict[str, Any]]]:
    """Resolve CLI identities from an administrator-controlled local file."""
    mapping = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(mapping, dict) or not isinstance(mapping.get("students"), list):
        raise ValueError("scope mapping must contain owner_user_id and students")
    owner = positive_id(mapping.get("owner_user_id"), "owner_user_id")
    students: Dict[str, int] = {}
    seen_pks = set()
    for row in mapping["students"]:
        if not isinstance(row, dict) or not isinstance(row.get("student_id"), str) or not row["student_id"].strip():
            raise ValueError("invalid student in scope mapping")
        code = row["student_id"].strip()
        pk = positive_id(row.get("student_pk"), "student_pk")
        if code in students or pk in seen_pks:
            raise ValueError("ambiguous scope mapping")
        students[code] = pk
        seen_pks.add(pk)
    resolved = []
    for row in records:
        if not isinstance(row, dict) or not isinstance(row.get("student_id"), str):
            raise ValueError("invalid record for scope mapping")
        code = row["student_id"].strip()
        if code not in students:
            raise ValueError("student missing from trusted scope mapping")
        for field, expected in (("student_pk", students[code]), ("owner_user_id", owner)):
            if field in row and positive_id(row[field], field) != expected:
                raise ValueError("record conflicts with trusted scope mapping")
        trusted = dict(row, student_id=code, student_pk=students[code], owner_user_id=owner)
        if event_ledger_enabled:
            normalize_event_record(trusted, owner_user_id=owner)
        else:
            normalize_record(trusted)
        resolved.append(trusted)
    return owner, resolved


def main() -> None:
    parser = argparse.ArgumentParser(description="Deterministic student mastery engine.")
    parser.add_argument("--db", required=True, help="Explicit scoped SQLite database path.")
    parser.add_argument("--input", required=True, help="Path to normalized records json.")
    parser.add_argument("--scope-map", required=True, help="Administrator-controlled local identity mapping JSON.")
    parser.add_argument("--eta", type=float, default=0.25, help="Update speed.")
    parser.add_argument("--decay-lambda", type=float, default=0.008, help="Forgetting rate per day.")
    parser.add_argument("--event-ledger", action="store_true",
                        default=os.getenv("MASTERY_EVENT_LEDGER_ENABLED", "false").strip().lower() in {"true", "1", "yes"},
                        help="Use v2 immutable events; requires stable event_id and actor identity.")
    parser.add_argument("--actor-user-id", type=int, help="Trusted local operator identity for v2 audit.")
    args = parser.parse_args()

    if args.event_ledger and args.actor_user_id is None:
        parser.error("--event-ledger requires --actor-user-id")
    if args.event_ledger:
        positive_id(args.actor_user_id, "actor_user_id")
    owner, records = apply_trusted_scope_mapping(_load_json_records(Path(args.input)), Path(args.scope_map),
                                                event_ledger_enabled=args.event_ledger)
    cfg = EngineConfig(eta=args.eta, decay_lambda_per_day=args.decay_lambda)
    engine_config_payload(cfg)
    store = MasteryStore(Path(args.db), owner_user_id=owner)
    try:
        result = (ingest_event_records(store, records, cfg, actor_user_id=args.actor_user_id)
                  if args.event_ledger else ingest_records(store, records, cfg))
    finally:
        store.close()
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
