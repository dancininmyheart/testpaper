import io

import pytest


@pytest.fixture
def platform(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setenv("APP_STORAGE_ROOT", str(tmp_path / "storage"))
    monkeypatch.setenv("MASTERY_DB_PATH", str(tmp_path / "mastery.db"))
    monkeypatch.setenv("WORKER_ENABLED", "false")
    from backend.main import create_app
    app = create_app(start_worker=False)
    client = app.test_client()
    token = client.post("/api/v1/auth/login", json={"username": "teacher", "password": "teacher123"}).get_json()["data"]["token"]
    ctx = app.config["ctx"]
    ctx.paper_repo.create_project(project_id="p", title="test", subject="math", grade="8", created_by=2)
    try:
        yield ctx, client, {"Authorization": f"Bearer {token}"}
    finally:
        ctx.close()


def ready(ctx):
    ctx.paper_repo.save_questions(project_id="p", questions=[{"question_id": "Q1", "content": "reviewed"}])
    for state in ("extracting", "review_questions", "ready"):
        ctx.state_service.transition("p", state, actor_user_id=2)


def test_answer_upload_publication_failure_is_atomic(platform, monkeypatch):
    ctx, client, headers = platform
    ready(ctx)
    def fail(**kwargs):
        raise RuntimeError("publication failure")
    monkeypatch.setattr(ctx.analysis_service.repo, "create_job", fail)
    response = client.post("/api/v1/paper-projects/p/stage/upload-answer-key", headers=headers,
                           data={"answer_key_files": (io.BytesIO(b"fake"), "key.png")})
    assert response.status_code == 500
    assert ctx.paper_repo.get_project("p")["status"] == "ready"
    assert ctx.paper_repo.list_project_files("p") == []
    assert ctx.analysis_service.repo.list_jobs(limit=20) == []
    assert list(ctx.storage.root.rglob("*.png")) == []


def test_error_generation_requires_matching_failed_operation(platform):
    ctx, client, headers = platform
    ready(ctx)
    response = client.post("/api/v1/paper-projects/p/stage/generate-answers", headers=headers)
    assert response.status_code == 200
    job_id = response.get_json()["data"]["job_id"]
    ctx.analysis_service.repo.mark_job_failed(job_id, error_message="generation failed", stage_logs=[])
    ctx.state_service.transition("p", "error", actor_user_id=2)
    retried = client.post("/api/v1/paper-projects/p/stage/generate-answers", headers=headers)
    assert retried.status_code == 200
    assert ctx.paper_repo.get_project("p")["status"] == "generating_answers"


def test_invalid_project_retry_does_not_queue_job(platform):
    ctx, client, headers = platform
    ready(ctx)
    response = client.post("/api/v1/paper-projects/p/stage/generate-answers", headers=headers)
    job_id = response.get_json()["data"]["job_id"]
    ctx.analysis_service.repo.mark_job_failed(job_id, error_message="failed", stage_logs=[])
    # A newer completed workflow makes retrying this obsolete operation invalid.
    for state in ("ready", "recognizing", "review_scores", "completed"):
        ctx.state_service.transition("p", state, actor_user_id=2)
    response = client.post(f"/api/v1/analysis/jobs/{job_id}/retry", headers=headers)
    assert response.status_code == 400
    assert ctx.analysis_service.get_job(job_id)["status"] == "failed"


def test_delete_running_project_conflicts_and_keeps_data(platform):
    ctx, client, headers = platform
    ready(ctx)
    client.post("/api/v1/paper-projects/p/stage/generate-answers", headers=headers)
    job = ctx.analysis_service.repo.claim_next_queued_job()
    response = client.delete("/api/v1/paper-projects/p", headers=headers)
    assert response.status_code == 409
    assert ctx.paper_repo.get_project("p") is not None
    assert ctx.analysis_service.get_job(job["job_id"])["status"] == "running"


def test_delete_cancels_queued_and_refuses_retry(platform):
    ctx, client, headers = platform
    ready(ctx)
    response = client.post("/api/v1/paper-projects/p/stage/generate-answers", headers=headers)
    job_id = response.get_json()["data"]["job_id"]
    assert client.delete("/api/v1/paper-projects/p", headers=headers).status_code == 200
    assert ctx.analysis_service.get_job(job_id)["status"] == "canceled"
    assert ctx.analysis_service.repo.claim_next_queued_job() is None
    assert client.post(f"/api/v1/analysis/jobs/{job_id}/retry", headers=headers).status_code == 400


def test_reset_does_not_change_project_with_active_answer_generation(platform):
    ctx, client, headers = platform
    ready(ctx)
    client.post("/api/v1/paper-projects/p/stage/generate-answers", headers=headers)
    assert client.post("/api/v1/paper-projects/p/reset-to-ready", headers=headers).status_code == 409
    assert ctx.paper_repo.get_project("p")["status"] == "generating_answers"


def test_reset_reopens_completed_generated_paper(platform):
    ctx, client, headers = platform
    ready(ctx)
    for status in ("generating_paper", "paper_ready"):
        ctx.state_service.transition("p", status, actor_user_id=2)
    assert client.post("/api/v1/paper-projects/p/reset-to-ready", headers=headers).status_code == 200
    assert ctx.paper_repo.get_project("p")["status"] == "ready"
