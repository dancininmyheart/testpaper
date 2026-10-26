from __future__ import annotations

import math

import pytest

from mastery_api import MasteryApiService
from mastery_engine import EngineConfig, MasteryStore, ingest_event_records, register_engine_config


def event(event_id="original", *, revision=1, expected_revision=0, **changes):
    return {"student_pk": 10, "student_id": "S001", "event_id": event_id, "revision": revision,
            "expected_revision": expected_revision, "timestamp": "2026-01-01T00:00:00Z",
            "source_type": "exam", "source_id": "exam-1", "problem_id": "Q1", "score": 1, "max_score": 1,
            "evidence": {"skill_tags": ["K", "K2"], "confidence": 1, "method_correctness": 1}, **changes}


def test_queries_separate_recorded_and_as_of_and_never_write(tmp_path):
    store = MasteryStore(tmp_path / "mastery.db", owner_user_id=1)
    api = MasteryApiService(store._db, owner_user_id=1, event_ledger_enabled=True)
    try:
        result = ingest_event_records(store, [event()], actor_user_id=1)
        changes = store.conn.total_changes
        query = dict(student_id="S001", student_pk=10, recent_limit=20, as_of="2026-01-11T00:00:00Z")
        first = api.get_student_mastery(**query)
        second = api.get_student_mastery(**query)
        assert first == second
        assert first["skills"][0]["recorded_mastery"] == 0.625
        assert first["skills"][0]["mastery"] == 0.625
        assert first["skills"][0]["as_of_estimate"] == round(0.625 * math.exp(-0.008 * 10), 6)
        assert first["skills"][0]["uncertainty"] is None
        assert first["data_version"] == result["data_version"]
        report = api.get_student_report("S001", "30d", student_pk=10, as_of=query["as_of"])
        exam = api.get_exam_analysis("exam-1", as_of=query["as_of"])
        assert report["data_version"] == exam["data_version"] == first["data_version"]
        assert exam["attempt_count"] == 1
        assert store.conn.total_changes == changes
    finally:
        store.close()


def test_historical_commit_is_reproducible_and_half_batch_is_rejected(tmp_path):
    store = MasteryStore(tmp_path / "mastery.db", owner_user_id=1)
    api = MasteryApiService(store._db, owner_user_id=1, event_ledger_enabled=True)
    try:
        first = ingest_event_records(store, [event(), event("second", score=0)], actor_user_id=1)
        at = "2026-01-02T00:00:00Z"
        before = api.get_student_mastery("S001", 20, student_pk=10, as_of=at, data_version=first["data_version"])
        ingest_event_records(store, [event(revision=2, expected_revision=1, score=0)], actor_user_id=1)
        assert api.get_student_mastery("S001", 20, student_pk=10, as_of=at, data_version=first["data_version"]) == before
        assert api.get_student_mastery("S001", 20, student_pk=10, as_of=at)["skills"] != before["skills"]
        with pytest.raises(ValueError, match="committed"):
            api.get_student_mastery("S001", 20, student_pk=10, as_of=at, data_version=1)
    finally:
        store.close()


def test_latest_revision_selected_before_time_filter_and_config_must_exist(tmp_path):
    store = MasteryStore(tmp_path / "mastery.db", owner_user_id=1)
    api = MasteryApiService(store._db, owner_user_id=1, event_ledger_enabled=True)
    try:
        first = ingest_event_records(store, [event()], actor_user_id=1)
        ingest_event_records(store, [event(revision=2, expected_revision=1, timestamp="2026-02-01T00:00:00Z")], actor_user_id=1)
        query = dict(student_id="S001", student_pk=10, recent_limit=20, as_of="2026-01-02T00:00:00Z")
        assert api.get_student_mastery(**query)["skills"] == []
        assert api.get_student_mastery(**query)["estimate_status"] == "unestimated"
        assert len(api.get_student_mastery(**query, data_version=first["data_version"])["skills"]) == 2
        with pytest.raises(ValueError, match="config"):
            api.get_student_mastery(**query, config_hash="unknown")
        digest = register_engine_config(store._db, EngineConfig(eta=0.5))
        altered = api.get_student_mastery(**query, data_version=first["data_version"], config_hash=digest)
        assert altered["skills"][0]["recorded_mastery"] == 0.75
        assert altered["config_hash"] == digest
    finally:
        store.close()


def test_oversized_versions_and_ranges_are_input_errors(tmp_path):
    store = MasteryStore(tmp_path / "mastery.db", owner_user_id=1)
    api = MasteryApiService(store._db, owner_user_id=1, event_ledger_enabled=True)
    try:
        with pytest.raises(ValueError):
            api.get_student_mastery("S001", 20, student_pk=10, data_version=2**64)
        with pytest.raises(ValueError):
            api.get_student_report("S001", "100000000000d", student_pk=10)
    finally:
        store.close()
