from test_project_commands import platform, ready
from test_generation_execution import FakeExamGeneration


def test_generation_api_reuses_queue_retries_and_downloads_without_analysis_rows(platform, monkeypatch):
    ctx, client, headers = platform
    ready(ctx)
    generation = ctx.paper_generation_service
    fake = FakeExamGeneration(ctx.storage)
    generation.exam_generation_service = fake
    submit = "/api/v1/paper-projects/p/generate-similar-paper"
    first = client.post(submit, headers=headers)
    assert first.status_code == 200
    job_id = first.get_json()["data"]["job_id"]
    assert client.post(submit, headers=headers).get_json()["data"]["job_id"] == job_id
    assert ctx.worker.generation_service is generation
    fake.fail = True
    generation.process_next_queued_job()
    assert ctx.paper_repo.get_project("p")["status"] == "error"
    assert client.get("/api/v1/paper-projects/p", headers=headers).get_json()["data"]["can_retry_generation"] is True
    fake.fail = False
    retry = client.post(submit, headers=headers)
    assert retry.status_code == 200
    assert retry.get_json()["data"]["job_id"] == job_id
    generation.process_next_queued_job()
    assert ctx.paper_repo.get_project("p")["status"] == "paper_ready"
    assert client.get("/api/v1/paper-projects/p", headers=headers).get_json()["data"]["can_retry_generation"] is False
    content = client.get("/api/v1/paper-projects/p/generated-paper/content", headers=headers)
    assert content.status_code == 200
    assert content.get_json()["data"]["content"] == "# New generated paper"
    assert client.get("/api/v1/paper-projects/p/generated-paper", headers=headers).status_code == 200
    assert ctx.db.query_one("SELECT COUNT(*) AS n FROM analysis_jobs")["n"] == 0
    assert ctx.db.query_one("SELECT COUNT(*) AS n FROM analysis_results")["n"] == 0
    assert ctx.paper_repo.get_project("p")["student_count"] == 0
    assert generation.repo.get_job(job_id)["attempt_count"] == 2


def test_generation_running_blocks_delete_and_queued_generation_is_canceled(platform):
    ctx, client, headers = platform
    ready(ctx)
    generation = ctx.paper_generation_service
    generation.exam_generation_service = FakeExamGeneration(ctx.storage)
    job_id = client.post("/api/v1/paper-projects/p/generate-similar-paper", headers=headers).get_json()["data"]["job_id"]
    generation.repo.claim_next_queued_job()
    assert client.delete("/api/v1/paper-projects/p", headers=headers).status_code == 409
    generation.recover_stale_running_jobs()
    assert client.post("/api/v1/paper-projects/p/generate-similar-paper", headers=headers).status_code == 200
    assert client.delete("/api/v1/paper-projects/p", headers=headers).status_code == 200
    assert generation.repo.get_job(job_id)["status"] == "canceled"
    assert generation.repo.claim_next_queued_job() is None


def test_generated_download_rejects_other_project_path(platform, tmp_path):
    ctx, client, headers = platform
    other = ctx.storage.root / "generated_exams" / "other" / "private.md"
    other.parent.mkdir(parents=True)
    other.write_text("private", encoding="utf-8")
    ctx.paper_repo.update_project_data("p", generated_paper_path=str(other))
    for suffix in ("", "/content", "/pdf"):
        assert client.get(f"/api/v1/paper-projects/p/generated-paper{suffix}", headers=headers).status_code == 404
