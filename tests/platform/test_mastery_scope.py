from __future__ import annotations

import sqlite3

import pytest

from backend.infrastructure.db import Database
from mastery_engine import MasteryStore, _mastery_schema_migration, ingest_records


def scoped_record(student_pk=10, **changes):
    return {"student_pk": student_pk, "student_id": "S001", "timestamp": "2026-01-01T00:00:00+00:00",
            "problem_id": "Q1", "source_type": "exam", "source_id": "exam-1", "score": 10,
            "max_score": 10, "skill_tags": ["algebra"], **changes}


def test_store_requires_owner_before_opening_database(tmp_path):
    path = tmp_path / "mastery.db"
    with pytest.raises((TypeError, ValueError)):
        MasteryStore(path)
    assert not path.exists()


def test_same_codes_are_isolated_and_exam_ignores_practice(tmp_path):
    path = tmp_path / "mastery.db"
    first = MasteryStore(path, owner_user_id=1)
    second = MasteryStore(path, owner_user_id=2)
    try:
        ingest_records(first, [scoped_record(), scoped_record(source_type="practice", problem_id="P1")])
        ingest_records(second, [scoped_record(20, score=0)])
        assert first.list_student_mastery(20) == []
        assert len(first.list_recent_changes(10)) == 2
        assert len(first.list_exam_analysis("exam-1")) == 1
        assert first.list_exam_analysis("exam-1")[0]["score_ratio"] == 1
        assert second.list_exam_analysis("exam-1")[0]["score_ratio"] == 0
    finally:
        first.close()
        second.close()


def test_failed_evidence_write_rolls_back_mastery_and_prior_records(tmp_path, monkeypatch):
    store = MasteryStore(tmp_path / "mastery.db", owner_user_id=1)
    original = store.add_evidence
    def fail_second(**fields):
        if fields["problem_id"] == "Q2":
            raise sqlite3.OperationalError("injected write failure")
        original(**fields)
    monkeypatch.setattr(store, "add_evidence", fail_second)
    try:
        with pytest.raises(sqlite3.OperationalError):
            ingest_records(store, [scoped_record(), scoped_record(problem_id="Q2")])
        assert store.list_student_mastery(10) == []
        assert store.list_recent_changes(10) == []
    finally:
        store.close()


def test_invalid_batch_never_partially_writes(tmp_path):
    store = MasteryStore(tmp_path / "mastery.db", owner_user_id=1)
    try:
        for bad in (scoped_record(student_pk=None), scoped_record(score="invalid"), scoped_record(score=float("nan")),
                    scoped_record(score={}), scoped_record(max_score="0"), scoped_record(owner_user_id=2)):
            with pytest.raises(ValueError):
                ingest_records(store, [scoped_record(), bad])
        assert store.list_recent_changes(10) == []
    finally:
        store.close()


def test_legacy_upgrade_preserves_rows_but_never_assigns_an_owner(tmp_path):
    path = tmp_path / "legacy.db"
    db = Database(path, migrations=[_mastery_schema_migration])
    db.execute("INSERT INTO student_mastery VALUES ('S001','algebra',0.9,'2026-01-01',0.1)")
    db.close()
    store = MasteryStore(path, owner_user_id=1)
    try:
        assert store.list_student_mastery(10) == []
        assert store.conn.execute("SELECT COUNT(*) FROM legacy_student_mastery").fetchone()[0] == 1
        assert store.conn.execute("SELECT COUNT(*) FROM student_mastery").fetchone()[0] == 0
    finally:
        store.close()


def test_standalone_http_cannot_open_platform_database(tmp_path):
    from mastery_api import run_server
    path = tmp_path / "mastery.db"
    with pytest.raises(PermissionError, match="Flask"):
        run_server(path, "127.0.0.1", 0)
    assert not path.exists()


def test_legacy_http_handler_does_not_trust_owner_query():
    from http.server import ThreadingHTTPServer
    from threading import Thread
    from urllib.error import HTTPError
    from urllib.request import urlopen
    from mastery_api import make_handler

    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(object()))
    thread = Thread(target=server.handle_request)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/student/S001/mastery?owner_user_id=1&student_pk=10"
        with pytest.raises(HTTPError) as error:
            urlopen(url, timeout=3)
        assert error.value.code == 403
        error.value.close()
    finally:
        thread.join(timeout=3)
        server.server_close()


def test_cli_requires_a_trusted_mapping_before_opening_database(tmp_path, monkeypatch):
    import json
    import mastery_engine
    source = tmp_path / "records.json"
    source.write_text(json.dumps([scoped_record()]), encoding="utf-8")
    path = tmp_path / "mastery.db"
    monkeypatch.setattr("sys.argv", ["mastery_engine.py", "--input", str(source), "--db", str(path)])
    with pytest.raises(SystemExit):
        mastery_engine.main()
    assert not path.exists()


def test_cli_uses_mapping_and_rejects_unknown_students(tmp_path, monkeypatch):
    import json
    import mastery_engine
    mapping = tmp_path / "trusted.json"
    mapping.write_text(json.dumps({"owner_user_id": 3, "students": [{"student_id": "S001", "student_pk": 10}]}), encoding="utf-8")
    source = tmp_path / "records.json"
    source.write_text(json.dumps([scoped_record()]), encoding="utf-8")
    path = tmp_path / "mastery.db"
    monkeypatch.setattr("sys.argv", ["mastery_engine.py", "--input", str(source), "--db", str(path), "--scope-map", str(mapping)])
    mastery_engine.main()
    store = MasteryStore(path, owner_user_id=3)
    try:
        assert len(store.list_recent_changes(10)) == 1
    finally:
        store.close()
    source.write_text(json.dumps([scoped_record(student_id="unknown")]), encoding="utf-8")
    with pytest.raises(ValueError, match="mapping"):
        mastery_engine.main()


def test_temporal_helper_requires_an_explicit_store_and_internal_student(tmp_path):
    from temporal_analysis_demo import run_temporal_demo
    untrusted_path = tmp_path / "never-open.db"
    payload = {"records": [scoped_record()], "db_path": str(untrusted_path)}
    with pytest.raises(TypeError):
        run_temporal_demo(payload)
    store = MasteryStore(tmp_path / "scoped.db", owner_user_id=1)
    try:
        result = run_temporal_demo(payload, store=store, student_pk=10)
        assert result["updates_applied"] == 1
        assert len(result["recent_change_reasons"]) == 1
        assert not untrusted_path.exists()
    finally:
        store.close()


def test_context_free_legacy_service_explicitly_rejects_temporal_writes(tmp_path):
    from backend.application.legacy_api import LegacyDemoApiService
    path = tmp_path / "never-open.db"
    with pytest.raises(PermissionError, match="authenticated"):
        LegacyDemoApiService(demo_service=object()).run_temporal(
            {"records": [scoped_record()], "owner_user_id": 1, "db_path": str(path)}
        )
    assert not path.exists()


def test_standalone_demo_http_explicitly_rejects_temporal_writes(tmp_path):
    import json
    from http.server import ThreadingHTTPServer
    from threading import Thread
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen
    from demo.http_app import make_handler

    path = tmp_path / "never-open.db"
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(object()))
    thread = Thread(target=server.handle_request)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/api/demo/temporal/run"
        body = json.dumps({"records": [scoped_record()], "owner_user_id": 1, "db_path": str(path)}).encode()
        request = Request(url, data=body, headers={"Content-Type": "application/json"})
        with pytest.raises(HTTPError) as error:
            urlopen(request, timeout=3)
        assert error.value.code == 403
        assert "authenticated" in error.value.read().decode()
        error.value.close()
        assert not path.exists()
    finally:
        thread.join(timeout=3)
        server.server_close()
