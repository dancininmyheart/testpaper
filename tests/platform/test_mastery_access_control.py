from __future__ import annotations

from datetime import datetime, timezone

import pytest


@pytest.fixture
def platform(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setenv("APP_STORAGE_ROOT", str(tmp_path / "storage"))
    monkeypatch.setenv("MASTERY_DB_PATH", str(tmp_path / "mastery.db"))
    monkeypatch.setenv("WORKER_ENABLED", "false")
    from backend.main import create_app

    app = create_app(start_worker=False)
    ctx = app.config["ctx"]
    ctx.auth_service.ensure_default_user(username="other", password="test-password", role="teacher")
    client = app.test_client()
    accounts = {}
    for name, password in (("teacher", "teacher123"), ("other", "test-password"), ("admin", "admin123")):
        response = client.post("/api/v1/auth/login", json={"username": name, "password": password})
        data = response.get_json()["data"]
        accounts[name] = {"headers": {"Authorization": f"Bearer {data['token']}"}, "id": data["user"]["id"]}
    yield client, ctx, accounts
    ctx.close()


def record(student_id="S001", **changes):
    item = {"student_id": student_id, "timestamp": datetime.now(timezone.utc).isoformat(),
            "problem_id": "Q1", "source_type": "exam", "source_id": "exam-1",
            "score": 10, "max_score": 10, "skill_tags": ["algebra"]}
    return dict(item, **changes)


def create_student(client, account, student_id="S001"):
    response = client.post("/api/v1/students", headers=account["headers"],
                           json={"student_id": student_id, "name": "Test student", "grade": "8"})
    assert response.status_code == 200
    return response.get_json()["data"]


def ingest(client, account, records, **extra):
    return client.post("/api/v1/mastery/events:ingest", headers=account["headers"],
                       json={"records": records, **extra})


def test_mastery_rejects_anonymous_and_foreign_students(platform):
    client, ctx, accounts = platform
    create_student(client, accounts["other"], "private")
    assert ingest(client, accounts["other"], [record("private")]).status_code == 200
    assert client.get("/api/v1/students/private/mastery").status_code == 401
    for suffix in ("mastery", "report"):
        response = client.get(f"/api/v1/students/private/{suffix}", headers=accounts["teacher"]["headers"])
        assert response.status_code == 404
    response = ingest(client, accounts["teacher"], [record("private", score=0)])
    assert response.status_code == 404


def test_same_student_and_exam_codes_are_isolated(platform):
    client, ctx, accounts = platform
    for name, score in (("teacher", 10), ("other", 0)):
        create_student(client, accounts[name])
        assert ingest(client, accounts[name], [record(score=score)]).status_code == 200
    for name, ratio in (("teacher", 1.0), ("other", 0.0)):
        response = client.get("/api/v1/exams/exam-1/analysis", headers=accounts[name]["headers"])
        skills = response.get_json()["data"]["problems"][0]["skills"]
        assert len(skills) == 1
        assert skills[0]["score_ratio"] == ratio
        response = client.get("/api/v1/students/S001/mastery", headers=accounts[name]["headers"])
        assert len(response.get_json()["data"]["recent_change_reasons"]) == 1


def test_entire_batch_is_authorized_before_any_write(platform):
    client, ctx, accounts = platform
    create_student(client, accounts["teacher"])
    create_student(client, accounts["other"], "private")
    response = ingest(client, accounts["teacher"], [record(), record("private")])
    assert response.status_code == 404
    assert ctx.mastery_service._db.query_one("SELECT COUNT(*) AS n FROM evidence_chain")["n"] == 0


def test_forged_internal_identity_and_owner_are_rejected(platform):
    client, ctx, accounts = platform
    create_student(client, accounts["teacher"])
    victim = create_student(client, accounts["other"])
    for payload in ({"owner_user_id": accounts["other"]["id"]}, {"student_pk": victim["id"]}):
        response = ingest(client, accounts["teacher"], [record(**payload)])
        assert response.status_code in (400, 403)
    response = ingest(client, accounts["teacher"], [record()], owner_user_id=accounts["other"]["id"])
    assert response.status_code == 403
    assert ctx.mastery_service._db.query_one("SELECT COUNT(*) AS n FROM evidence_chain")["n"] == 0


def test_admin_requires_explicit_owner(platform):
    client, ctx, accounts = platform
    create_student(client, accounts["teacher"])
    assert ingest(client, accounts["teacher"], [record()]).status_code == 200
    path = "/api/v1/students/S001/mastery"
    assert client.get(path, headers=accounts["admin"]["headers"]).status_code == 400
    response = client.get(path, headers=accounts["admin"]["headers"],
                          query_string={"owner_user_id": accounts["teacher"]["id"]})
    assert response.status_code == 200
    assert ingest(client, accounts["admin"], [record()], owner_user_id=accounts["teacher"]["id"]).status_code == 200


def test_project_bound_ingest_checks_project_owner(platform):
    client, ctx, accounts = platform
    create_student(client, accounts["teacher"])
    ctx.paper_repo.create_project(project_id="foreign-project", title="Foreign", subject="math", grade="8",
                                  created_by=accounts["other"]["id"])
    response = ingest(client, accounts["teacher"], [record(project_id="foreign-project")])
    assert response.status_code == 403
    assert ctx.mastery_service._db.query_one("SELECT COUNT(*) AS n FROM evidence_chain")["n"] == 0


def test_legacy_temporal_uses_configured_service_not_payload_database(platform, tmp_path):
    client, ctx, accounts = platform
    create_student(client, accounts["teacher"])
    untrusted_path = tmp_path / "not-a-database.txt"
    untrusted_path.write_bytes(b"must remain unchanged")
    response = client.post("/api/demo/temporal/run", headers=accounts["teacher"]["headers"],
                           json={"records": [record()], "db_path": str(untrusted_path)})
    assert response.status_code == 200
    data = response.get_json()
    assert data["ok"] is True
    assert data["result"]["updates_applied"] == 1
    assert len(data["result"]["skills"]) == 1
    assert untrusted_path.read_bytes() == b"must remain unchanged"


def test_legacy_temporal_cannot_write_foreign_student(platform):
    client, ctx, accounts = platform
    create_student(client, accounts["other"], "private")
    response = client.post("/api/demo/temporal/run", headers=accounts["teacher"]["headers"],
                           json={"records": [record("private")]})
    assert response.status_code == 404
    assert ctx.mastery_service._db.query_one("SELECT COUNT(*) AS n FROM evidence_chain")["n"] == 0


def test_event_ledger_api_requires_ids_handles_conflicts_and_queries_versions(platform):
    client, ctx, accounts = platform
    ctx.mastery_service.event_ledger_enabled = True
    create_student(client, accounts["teacher"])
    assert ingest(client, accounts["teacher"], [record()]).status_code == 400
    item = record(event_id="stable", revision=1, expected_revision=0, timestamp="2026-01-01T00:00:00Z")
    first = ingest(client, accounts["teacher"], [item])
    assert first.status_code == 200
    version = first.get_json()["data"]["data_version"]
    again = ingest(client, accounts["teacher"], [item])
    assert again.get_json()["data"]["duplicates"] == 1
    assert ingest(client, accounts["teacher"], [dict(item, score=0)]).status_code == 409
    for path in ("/api/v1/students/S001/mastery", "/api/v1/students/S001/report",
                 "/api/v1/exams/exam-1/analysis", "/api/v1/exams/exam-1/group-summary"):
        response = client.get(path, headers=accounts["teacher"]["headers"],
                              query_string={"as_of": "2026-01-02T00:00:00Z", "data_version": version})
        assert response.status_code == 200
        assert response.get_json()["data"]["data_version"] == version


def test_event_ledger_keeps_owner_authorization_and_forbids_forged_migration_origin(platform):
    client, ctx, accounts = platform
    ctx.mastery_service.event_ledger_enabled = True
    create_student(client, accounts["teacher"])
    victim = create_student(client, accounts["other"], "private")
    item = record(event_id="stable")
    assert ingest(client, accounts["teacher"], [item, record("private", event_id="other")]).status_code == 404
    assert ingest(client, accounts["teacher"], [dict(item, student_pk=victim["id"])]).status_code == 403
    assert ingest(client, accounts["teacher"], [dict(item, _origin={"backup_id": "fake"})]).status_code == 400
    assert ctx.mastery_service._db.query_one("SELECT COUNT(*) FROM mastery_event_revisions")[0] == 0


def test_event_mirror_failure_is_explicit_and_retry_never_reapplies(platform, monkeypatch):
    client, ctx, accounts = platform
    ctx.mastery_service.event_ledger_enabled = True
    create_student(client, accounts["teacher"])
    def fail(**kwargs):
        raise RuntimeError("main database audit is unavailable")
    monkeypatch.setattr(ctx.mastery_service.event_repo, "add_event", fail)
    item = record(event_id="stable")
    first = ingest(client, accounts["teacher"], [item]).get_json()["data"]
    assert first["audit_recorded"] is False
    second = ingest(client, accounts["teacher"], [item]).get_json()["data"]
    assert second["revisions_inserted"] == 0
    assert second["duplicates"] == 1
    assert ctx.mastery_service._db.query_one("SELECT COUNT(*) FROM mastery_event_revisions")[0] == 1


def test_authenticated_temporal_event_mode_reuses_receipt_and_maps_conflict(platform):
    client, ctx, accounts = platform
    ctx.mastery_service.event_ledger_enabled = True
    create_student(client, accounts["teacher"])
    path = "/api/demo/temporal/run"
    payload = {"records": [record(event_id="temporal", timestamp="2026-01-01T00:00:00Z")],
               "as_of": "2026-01-02T00:00:00Z"}
    first = client.post(path, headers=accounts["teacher"]["headers"], json=payload).get_json()["result"]
    again = client.post(path, headers=accounts["teacher"]["headers"], json=payload).get_json()["result"]
    assert first["skills"] == again["skills"]
    assert first["as_of"] == "2026-01-02T00:00:00.000000+00:00"
    assert again["duplicates"] == 1
    payload["records"][0]["score"] = 0
    assert client.post(path, headers=accounts["teacher"]["headers"], json=payload).status_code == 409
