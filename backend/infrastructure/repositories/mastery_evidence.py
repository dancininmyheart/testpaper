"""Scoped immutable mastery revisions and replaceable v2 projections."""
from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any

from backend.domain.learning_evidence import canonical_payload_hash
from backend.domain.mastery_events import (
    DEFAULT_CONFIG, MODEL_VERSION, MasteryRevisionConflict, config_hash, integer,
)


def mastery_event_migration(db: Any) -> None:
    statements = [
        """CREATE TABLE IF NOT EXISTS mastery_event_revisions (
            seq INTEGER PRIMARY KEY AUTOINCREMENT, commit_version INTEGER NOT NULL,
            owner_user_id INTEGER NOT NULL CHECK(owner_user_id>0), student_pk INTEGER NOT NULL CHECK(student_pk>0),
            event_id TEXT NOT NULL, revision INTEGER NOT NULL CHECK(revision>0),
            occurred_at TEXT NOT NULL, recorded_at TEXT NOT NULL, state TEXT NOT NULL CHECK(state IN ('active','void')),
            normalized_payload TEXT NOT NULL, payload_hash TEXT NOT NULL, hash_version TEXT NOT NULL,
            actor_user_id INTEGER NOT NULL, revision_reason TEXT NOT NULL,
            origin_backup_id TEXT, origin_table TEXT, origin_row_id INTEGER,
            UNIQUE(owner_user_id, student_pk, event_id, revision))""",
        "CREATE INDEX IF NOT EXISTS idx_mastery_events_scope ON mastery_event_revisions(owner_user_id,student_pk,event_id,revision)",
        "CREATE INDEX IF NOT EXISTS idx_mastery_events_commit ON mastery_event_revisions(owner_user_id,commit_version)",
        """CREATE TABLE IF NOT EXISTS mastery_model_configs (
            config_hash TEXT PRIMARY KEY, algorithm_version TEXT NOT NULL, config_json TEXT NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS mastery_skill_state_v2 (
            owner_user_id INTEGER NOT NULL, student_pk INTEGER NOT NULL, skill_id TEXT NOT NULL,
            recorded_mastery REAL NOT NULL, last_observed_at TEXT NOT NULL, observation_count INTEGER NOT NULL,
            model_version TEXT NOT NULL, config_hash TEXT NOT NULL, data_version INTEGER NOT NULL,
            PRIMARY KEY(owner_user_id,student_pk,skill_id))""",
        """CREATE TABLE IF NOT EXISTS mastery_evidence_projection_v2 (
            owner_user_id INTEGER NOT NULL, student_pk INTEGER NOT NULL, event_id TEXT NOT NULL,
            revision INTEGER NOT NULL, skill_id TEXT NOT NULL, occurred_at TEXT NOT NULL,
            source_type TEXT NOT NULL, source_id TEXT NOT NULL, problem_id TEXT NOT NULL,
            score_ratio REAL NOT NULL, s_before REAL NOT NULL, s_after REAL NOT NULL, evidence_json TEXT NOT NULL,
            observation_kind TEXT NOT NULL, model_version TEXT NOT NULL, config_hash TEXT NOT NULL, data_version INTEGER NOT NULL,
            PRIMARY KEY(owner_user_id,student_pk,event_id,revision,skill_id))""",
        "CREATE INDEX IF NOT EXISTS idx_mastery_projection_exam ON mastery_evidence_projection_v2(owner_user_id,source_type,source_id)",
        """CREATE TRIGGER IF NOT EXISTS mastery_events_no_update BEFORE UPDATE ON mastery_event_revisions
            BEGIN SELECT RAISE(ABORT, 'mastery event revisions are immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS mastery_events_no_delete BEFORE DELETE ON mastery_event_revisions
            BEGIN SELECT RAISE(ABORT, 'mastery event revisions are immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS mastery_configs_no_update BEFORE UPDATE ON mastery_model_configs
            BEGIN SELECT RAISE(ABORT, 'mastery model configurations are immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS mastery_configs_no_delete BEFORE DELETE ON mastery_model_configs
            BEGIN SELECT RAISE(ABORT, 'mastery model configurations are immutable'); END""",
    ]
    with db.transaction():
        for sql in statements:
            db.execute(sql)
        db.execute("INSERT OR IGNORE INTO mastery_model_configs VALUES (?, ?, ?)",
                   (config_hash(DEFAULT_CONFIG), MODEL_VERSION, json.dumps(DEFAULT_CONFIG, sort_keys=True)))


class MasteryEvidenceRepository:
    def __init__(self, db: Any, *, owner_user_id: int):
        self.db = db
        self.owner_user_id = integer(owner_user_id, "owner_user_id")

    @contextmanager
    def read_snapshot(self):
        """Consistent read transaction without acquiring a SQLite write lock."""
        with self.db.with_lock():
            owns_transaction = not self.db.conn.in_transaction
            if owns_transaction:
                self.db.conn.execute("BEGIN")
            try:
                yield
            finally:
                if owns_transaction:
                    self.db.conn.rollback()

    def data_version(self, requested: Any = None) -> int:
        if requested is None:
            row = self.db.query_one("SELECT COALESCE(MAX(commit_version),0) AS version FROM mastery_event_revisions WHERE owner_user_id=?",
                                    (self.owner_user_id,))
            return int(row["version"])
        value = integer(requested, "data_version", minimum=0)
        if value and self.db.query_one(
            "SELECT 1 FROM mastery_event_revisions WHERE owner_user_id=? AND commit_version=? LIMIT 1",
            (self.owner_user_id, value),
        ) is None:
            raise ValueError("data_version must be a committed boundary in this owner scope")
        return value

    def append_revisions(self, events: list[dict[str, Any]], *, actor_user_id: int) -> dict[str, Any]:
        """Called inside the ingestion transaction, before publishing projections."""
        if not self.db.conn.in_transaction:
            raise RuntimeError("event append requires a transaction")
        actor = integer(actor_user_id, "actor_user_id")
        pending: dict[tuple[int, str, int], dict[str, Any]] = {}
        receipts_by_key: dict[tuple[int, str, int], dict[str, Any]] = {}
        heads: dict[tuple[int, str], int] = {}
        origins: dict[tuple[int, str], Any] = {}
        existing_by_key = {}
        latest_by_event = {}
        # Full replay already needs the affected students' histories. Fetch
        # revisions in batches instead of doing two SQL queries per new event.
        for student_pk in sorted({event["student_pk"] for event in events}):
            for row in self.db.query_all("SELECT * FROM mastery_event_revisions WHERE owner_user_id=? AND student_pk=?",
                                         (self.owner_user_id, student_pk)):
                key = (row["student_pk"], row["event_id"], row["revision"])
                existing_by_key[key] = row
                if key[:2] not in latest_by_event or row["revision"] > latest_by_event[key[:2]]["revision"]:
                    latest_by_event[key[:2]] = row
        for event in sorted(events, key=lambda item: (item["student_pk"], item["event_id"], item["revision"])):
            key = (event["student_pk"], event["event_id"], event["revision"])
            head_key = key[:2]
            if head_key not in heads:
                latest = latest_by_event.get(head_key)
                heads[head_key] = int(latest["revision"]) if latest else 0
                origins[head_key] = json.loads(latest["normalized_payload"])["origin"] if latest else event.get("origin")
            origin = origins[head_key]
            if event.get("origin") is not None and event["origin"] != origin:
                raise MasteryRevisionConflict("event origin cannot be changed by a revision")
            # A normal teacher correction cannot submit reserved migration
            # metadata; retain the verified origin from the original event.
            if event.get("origin") != origin:
                payload = json.loads(event["normalized_payload"])
                payload["origin"] = origin
                event = dict(event, origin=origin, payload_hash=canonical_payload_hash(payload),
                             normalized_payload=json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False))
            existing = pending.get(key) or existing_by_key.get(key)
            if existing is not None:
                if existing["payload_hash"] != event["payload_hash"]:
                    raise MasteryRevisionConflict("event revision already exists with different content")
                if key not in pending:
                    receipts_by_key[key] = self._receipt(existing, duplicate=True)
                continue
            if heads[head_key] != event["expected_revision"]:
                raise MasteryRevisionConflict("expected_revision is not the current event revision")
            heads[head_key] = event["revision"]
            pending[key] = event
        last_seq = int(self.db.query_one("SELECT COALESCE(MAX(seq),0) AS seq FROM mastery_event_revisions")["seq"])
        commit_version = last_seq + len(pending)
        recorded_at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        for offset, (key, event) in enumerate(pending.items(), 1):
            origin = event.get("origin") or {}
            seq = last_seq + offset
            self.db.execute("""INSERT INTO mastery_event_revisions (
                seq,commit_version,owner_user_id,student_pk,event_id,revision,occurred_at,recorded_at,state,
                normalized_payload,payload_hash,hash_version,actor_user_id,revision_reason,
                origin_backup_id,origin_table,origin_row_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (seq, commit_version, self.owner_user_id, *key, event["occurred_at"], recorded_at, event["state"],
                 event["normalized_payload"], event["payload_hash"], event["hash_version"], actor, event["revision_reason"],
                 origin.get("backup_id"), origin.get("source_table"), origin.get("old_row_id")))
            receipts_by_key[key] = {"event_id": key[1], "student_pk": key[0], "revision": key[2],
                                    "seq": seq, "commit_version": commit_version, "recorded_at": recorded_at,
                                    "payload_hash": event["payload_hash"], "duplicate": False}
        receipts = []
        seen = set()
        for event in events:
            key = (event["student_pk"], event["event_id"], event["revision"])
            receipt = dict(receipts_by_key[key])
            if key in seen:
                receipt["duplicate"] = True
            receipts.append(receipt)
            seen.add(key)
        return {"records_received": len(events), "revisions_inserted": len(pending),
                "duplicates": len(events) - len(pending), "receipts": receipts,
                "data_version": commit_version if pending else self.data_version(),
                "affected_students": sorted({key[0] for key in pending})}

    @staticmethod
    def _receipt(row: Any, *, duplicate: bool) -> dict[str, Any]:
        return {key: row[key] for key in ("event_id", "student_pk", "revision", "seq", "commit_version", "recorded_at", "payload_hash")} | {"duplicate": duplicate}

    def effective_events(self, *, data_version: int, student_pk: int | None = None) -> list[dict[str, Any]]:
        args = [self.owner_user_id, data_version]
        condition = ""
        if student_pk is not None:
            condition = " AND student_pk=?"
            args.append(integer(student_pk, "student_pk"))
        rows = self.db.query_all(f"""SELECT * FROM mastery_event_revisions
            WHERE owner_user_id=? AND commit_version<=? {condition}
            ORDER BY student_pk,event_id,revision DESC""", tuple(args))
        latest = {}
        for row in rows:
            key = (row["student_pk"], row["event_id"])
            if key not in latest:
                latest[key] = dict(row)
        return sorted(latest.values(), key=lambda item: (item["occurred_at"], item["event_id"], item["student_pk"]))
