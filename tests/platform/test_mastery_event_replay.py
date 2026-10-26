from __future__ import annotations

import json

import pytest

from mastery_engine import MasteryStore, ingest_event_records


def event(event_id, score, *, timestamp="2026-01-01T00:00:00+00:00", **changes):
    return {"student_pk": 10, "student_id": "S001", "event_id": event_id, "revision": 1,
            "expected_revision": 0, "timestamp": timestamp, "source_type": "exam", "source_id": "exam",
            "problem_id": "Q1", "score": score, "max_score": 1,
            "evidence": {"skill_tags": ["K"], "confidence": 1, "method_correctness": 1}, **changes}


def ingest(store, records):
    return ingest_event_records(store, records, actor_user_id=1)


def state(store):
    return [dict(row) for row in store.conn.execute("SELECT skill_id,recorded_mastery,last_observed_at,observation_count FROM mastery_skill_state_v2 ORDER BY skill_id")]


def test_out_of_order_and_equal_time_events_have_identical_projections(tmp_path):
    rows = [event("b", 1), event("a", 0), event("later", 1, timestamp="2026-02-01T00:00:00Z")]
    stores = [MasteryStore(tmp_path / f"{index}.db", owner_user_id=1) for index in range(3)]
    try:
        ingest(stores[0], rows)
        for row in reversed(rows):
            ingest(stores[1], [row])
        for row in (rows[2], rows[0], rows[1]):
            ingest(stores[2], [row])
        assert state(stores[0]) == state(stores[1]) == state(stores[2])
        assert state(stores[0])[0]["last_observed_at"].startswith("2026-02-01")
    finally:
        for store in stores:
            store.close()


def test_real_retry_is_new_event_but_revision_void_and_skill_changes_replace(tmp_path):
    store = MasteryStore(tmp_path / "mastery.db", owner_user_id=1)
    try:
        ingest(store, [event("attempt-1", 1), event("attempt-2", 1)])
        assert state(store)[0]["observation_count"] == 2
        assert state(store)[0]["recorded_mastery"] == 0.71875
        ingest(store, [event("attempt-1", 0, revision=2, expected_revision=1,
                             evidence={"skill_tags": ["NEW"], "confidence": 1, "method_correctness": 1})])
        assert {row["skill_id"]: row["observation_count"] for row in state(store)} == {"K": 1, "NEW": 1}
        ingest(store, [event("attempt-2", None, revision=2, expected_revision=1, state="void")])
        assert [row["skill_id"] for row in state(store)] == ["NEW"]
        assert store.conn.execute("SELECT COUNT(*) FROM mastery_event_revisions").fetchone()[0] == 4
        assert store.conn.execute("SELECT COUNT(*) FROM mastery_evidence_projection_v2").fetchone()[0] == 1
    finally:
        store.close()


def test_projection_failure_rolls_back_event_and_state(tmp_path, monkeypatch):
    store = MasteryStore(tmp_path / "mastery.db", owner_user_id=1)
    try:
        ingest(store, [event("first", 1)])
        before = state(store)
        original = store._db.execute
        def fail(sql, params=()):
            if sql.startswith("INSERT INTO mastery_evidence_projection_v2"):
                raise RuntimeError("projection failure")
            return original(sql, params)
        monkeypatch.setattr(store._db, "execute", fail)
        with pytest.raises(RuntimeError, match="projection failure"):
            ingest(store, [event("second", 0)])
        assert state(store) == before
        assert store.conn.execute("SELECT COUNT(*) FROM mastery_event_revisions").fetchone()[0] == 1
    finally:
        store.close()


def test_replay_does_not_round_each_intermediate_update(tmp_path):
    store = MasteryStore(tmp_path / "mastery.db", owner_user_id=1)
    try:
        rows = [event(f"{index:04d}", 0.37) for index in range(25)]
        ingest(store, rows)
        expected = 0.37 + (0.5 - 0.37) * 0.75 ** 25
        assert state(store)[0]["recorded_mastery"] == round(expected, 6)
    finally:
        store.close()
