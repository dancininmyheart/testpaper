from __future__ import annotations

import json

import pytest

import mastery_engine
from mastery_engine import MasteryStore
from temporal_analysis_demo import run_temporal_demo


def event(**changes):
    return {"student_id": "S001", "student_pk": 10, "event_id": "saved-attempt-Q1",
            "revision": 1, "expected_revision": 0, "timestamp": "2026-01-01T00:00:00Z",
            "source_type": "exam", "source_id": "exam", "problem_id": "Q1", "score": 1, "max_score": 1,
            "skill_tags": ["K"], **changes}


def test_cli_event_mode_reuses_input_identity_and_requires_actor(tmp_path, monkeypatch, capsys):
    source, mapping, database = (tmp_path / name for name in ("events.json", "scope.json", "mastery.db"))
    source.write_text(json.dumps([event()]), encoding="utf-8")
    mapping.write_text(json.dumps({"owner_user_id": 2, "students": [{"student_id": "S001", "student_pk": 10}]}), encoding="utf-8")
    args = ["mastery_engine.py", "--event-ledger", "--input", str(source), "--scope-map", str(mapping), "--db", str(database)]
    monkeypatch.setattr("sys.argv", args)
    with pytest.raises(SystemExit):
        mastery_engine.main()
    assert not database.exists()
    monkeypatch.setattr("sys.argv", args + ["--actor-user-id", "1"])
    mastery_engine.main()
    capsys.readouterr()
    mastery_engine.main()
    last = json.loads(capsys.readouterr().out)
    assert last["duplicates"] == 1
    assert last["revisions_inserted"] == 0
    source.write_text(json.dumps([event(event_id=None)]), encoding="utf-8")
    with pytest.raises(ValueError, match="event_id"):
        mastery_engine.main()


def test_scoped_temporal_event_mode_preserves_revisions_and_reads_same_commit(tmp_path):
    store = MasteryStore(tmp_path / "mastery.db", owner_user_id=2)
    payload = {"records": [event()], "as_of": "2026-01-02T00:00:00Z", "db_path": str(tmp_path / "unopened.db")}
    try:
        first = run_temporal_demo(payload, store=store, student_pk=10, actor_user_id=1, event_ledger_enabled=True)
        repeat = run_temporal_demo(payload, store=store, student_pk=10, actor_user_id=1, event_ledger_enabled=True)
        assert first["skills"] == repeat["skills"]
        assert first["data_version"] == repeat["data_version"]
        assert repeat["duplicates"] == 1
        revised = run_temporal_demo({**payload, "records": [event(revision=2, expected_revision=1, score=0)]},
                                    store=store, student_pk=10, actor_user_id=1, event_ledger_enabled=True)
        assert revised["skills"][0]["recorded_mastery"] < first["skills"][0]["recorded_mastery"]
        assert not (tmp_path / "unopened.db").exists()
    finally:
        store.close()
