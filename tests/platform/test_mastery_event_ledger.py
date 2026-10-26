from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

import mastery_engine as engine


def event(event_id="attempt-Q1", *, revision=1, expected_revision=0, **changes):
    return {"student_pk": 10, "student_id": "S001", "event_id": event_id,
            "revision": revision, "expected_revision": expected_revision,
            "timestamp": "2026-01-01T00:00:00+00:00", "problem_id": "Q1",
            "source_type": "exam", "source_id": "exam-1", "score": 1, "max_score": 1,
            "grading_status": "graded", "skill_tags": ["algebra"], **changes}


def ingest(store, records):
    return engine.ingest_event_records(store, records, actor_user_id=1)


def test_same_revision_is_idempotent_and_conflicting_payload_is_atomic(tmp_path):
    store = engine.MasteryStore(tmp_path / "mastery.db", owner_user_id=1)
    try:
        first = ingest(store, [event()])
        duplicate = ingest(store, [event()])
        assert first["revisions_inserted"] == 1
        assert duplicate["revisions_inserted"] == 0
        assert duplicate["duplicates"] == 1
        assert first["receipts"][0]["seq"] == duplicate["receipts"][0]["seq"]
        assert first["data_version"] == duplicate["data_version"]
        with pytest.raises(engine.MasteryRevisionConflict):
            ingest(store, [event("new"), event(score=0)])
        assert store.conn.execute("SELECT COUNT(*) FROM mastery_event_revisions").fetchone()[0] == 1
        assert store.conn.execute("SELECT COUNT(*) FROM evidence_chain").fetchone()[0] == 0
    finally:
        store.close()


def test_missing_identity_or_score_never_creates_a_partial_batch(tmp_path):
    store = engine.MasteryStore(tmp_path / "mastery.db", owner_user_id=1)
    try:
        for changes in ({"event_id": None}, {"score": None}, {"score": float("nan")},
                        {"max_score": 0}, {"owner_user_id": 2}, {"grading_status": "missing"}):
            with pytest.raises(ValueError):
                ingest(store, [event("valid"), dict(event("invalid"), **changes)])
        assert store.conn.execute("SELECT COUNT(*) FROM mastery_event_revisions").fetchone()[0] == 0
    finally:
        store.close()


def test_batch_revision_order_is_validated_and_shares_one_commit_version(tmp_path):
    store = engine.MasteryStore(tmp_path / "mastery.db", owner_user_id=1)
    try:
        result = ingest(store, [event(revision=2, expected_revision=1, score=0), event()])
        rows = store.conn.execute("SELECT revision,commit_version FROM mastery_event_revisions ORDER BY revision").fetchall()
        assert [(row[0], row[1]) for row in rows] == [(1, 2), (2, 2)]
        assert result["data_version"] == 2
        with pytest.raises(engine.MasteryRevisionConflict):
            ingest(store, [event(revision=4, expected_revision=3)])
    finally:
        store.close()


def test_two_connections_cannot_publish_conflicting_revision(tmp_path):
    path = tmp_path / "mastery.db"
    stores = [engine.MasteryStore(path, owner_user_id=1) for _ in range(2)]
    try:
        ingest(stores[0], [event()])
        barrier = Barrier(2)
        def correct(index):
            barrier.wait()
            try:
                ingest(stores[index], [event(revision=2, expected_revision=1, score=index)])
                return "committed"
            except engine.MasteryRevisionConflict:
                return "conflict"
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(correct, (0, 1)))
        assert sorted(results) == ["committed", "conflict"]
        assert stores[0].conn.execute("SELECT COUNT(*) FROM mastery_event_revisions").fetchone()[0] == 2
    finally:
        for store in stores:
            store.close()


def test_event_schema_preserves_scoped_v1_history(tmp_path):
    path = tmp_path / "mastery.db"
    store = engine.MasteryStore(path, owner_user_id=1)
    try:
        engine.ingest_records(store, [event()])
        before = tuple(store.conn.execute("SELECT * FROM evidence_chain").fetchone())
        ingest(store, [event()])
        assert tuple(store.conn.execute("SELECT * FROM evidence_chain").fetchone()) == before
        assert store.conn.execute("SELECT COUNT(*) FROM mastery_model_configs").fetchone()[0] == 1
    finally:
        store.close()
    again = engine.MasteryStore(path, owner_user_id=1)
    try:
        assert again.conn.execute("SELECT COUNT(*) FROM mastery_event_revisions").fetchone()[0] == 1
    finally:
        again.close()


def test_upgrade_from_scope_schema_keeps_old_ids_and_ledger(tmp_path):
    from backend.infrastructure.db import Database
    path = tmp_path / "scope-v1.db"
    db = Database(path, migrations=engine.MASTERY_MIGRATIONS[:2])
    legacy = engine.MasteryStore(db, owner_user_id=1)
    engine.ingest_records(legacy, [event()])
    before = tuple(db.query_one("SELECT * FROM evidence_chain"))
    assert db.query_one("SELECT name FROM sqlite_master WHERE name='mastery_event_revisions'") is None
    db.close()
    upgraded = engine.MasteryStore(path, owner_user_id=1)
    try:
        assert tuple(upgraded.conn.execute("SELECT * FROM evidence_chain").fetchone()) == before
        assert upgraded.conn.execute("SELECT COUNT(*) FROM mastery_event_revisions").fetchone()[0] == 0
    finally:
        upgraded.close()


def test_ingestion_cannot_claim_a_savepoint_as_an_independent_commit(tmp_path):
    store = engine.MasteryStore(tmp_path / "mastery.db", owner_user_id=1)
    try:
        with store._db.transaction():
            with pytest.raises(RuntimeError, match="commit boundary"):
                ingest(store, [event()])
        assert store.conn.execute("SELECT COUNT(*) FROM mastery_event_revisions").fetchone()[0] == 0
    finally:
        store.close()


def test_v1_cannot_resume_writes_after_this_owner_has_event_history(tmp_path):
    store = engine.MasteryStore(tmp_path / "mastery.db", owner_user_id=1)
    try:
        ingest(store, [event()])
        with pytest.raises(ValueError, match="v1"):
            engine.ingest_records(store, [event()])
        assert store.conn.execute("SELECT COUNT(*) FROM evidence_chain").fetchone()[0] == 0
    finally:
        store.close()


def test_malformed_event_shapes_are_validation_errors(tmp_path):
    store = engine.MasteryStore(tmp_path / "mastery.db", owner_user_id=1)
    try:
        for invalid in (event(state=[]), event(grading_status=[]), event(student_pk=2**64),
                        event(timestamp="9999-12-31T23:59:59-01:00")):
            with pytest.raises(ValueError):
                ingest(store, [invalid])
    finally:
        store.close()
