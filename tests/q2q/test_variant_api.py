import io

import pytest
from PIL import Image

BASE = "/api/v1/question-variants"
PROJECT = "/api/v1/paper-projects/p"


class Engine:
    outcome = "passed"

    def snapshot(self):
        return {"test": True}

    def run(self, *, source, image, output, config, progress, figure_urls=None):
        self.figures = list(figure_urls or ())
        assert (source is None) != (image is None)
        if image:
            assert image.read_bytes().startswith(b"\x89PNG")
            source = dict(question_count=1, question={"stem": "原题", "type": "解答题",
                                                      "options": [], "subquestions": []})
        progress("verify", 1)
        candidate = {"type": "解答题", "stem": "计算 1+2", "options": [], "subquestions": []}
        solution = {"steps": ["加法"], "answers": ["3"], "selected_options": []}
        if self.outcome == "passed":
            (output / "result.md").write_text("新题", encoding="utf-8")
        return dict(source=source, question=candidate, reference_solution=solution,
                    generated_question={"question": candidate, "solution": solution},
                    status=self.outcome, candidate_attempt=1, attempts=1, stage="complete",
                    issues=[], verification={"status": self.outcome})


def auth(client, name):
    body = {"username": name, "password": name + "123"}
    token = client.post("/api/v1/auth/login", json=body).get_json()["data"]["token"]
    return {"Authorization": "Bearer " + token}


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setenv("MASTERY_DB_PATH", str(tmp_path / "mastery.db"))
    monkeypatch.setenv("APP_STORAGE_ROOT", str(tmp_path / "storage"))
    monkeypatch.setenv("WORKER_ENABLED", "false")
    monkeypatch.setenv("Q2Q_ENABLED", "true")
    from backend.main import create_app
    app = create_app(start_worker=False)
    client = app.test_client()
    ctx = app.config["ctx"]
    try:
        ctx.question_variant_service.engine = Engine()
        ctx.paper_repo.create_project(project_id="p", title="test", subject="math", grade="8", created_by=2)
        ctx.paper_repo.save_questions(project_id="p", questions=[
            dict(question_id="Q1", content="审定内容", question_type="solve")])
        for state in ("extracting", "review_questions", "ready"):
            ctx.state_service.transition("p", state, actor_user_id=2)
        yield ctx, client, auth(client, "teacher")
    finally:
        ctx.close()


def upload(client, headers, key="abc", color="red"):
    buf = io.BytesIO()
    Image.new("RGB", (32, 32), color).save(buf, "PNG")
    buf.seek(0)
    return client.post(BASE, headers=headers, data={"image": (buf, "题.png"), "request_id": key})


def add_figure(ctx, project="p", qid="Q1", category="question_images"):
    buf = io.BytesIO()
    Image.new("RGB", (36, 32), "blue").save(buf, "PNG")
    saved = ctx.storage.save_job_file(job_id=project, category=category, index=1,
                                      original_name="part.png", content=buf.getvalue(), content_type="image/png")
    file_id = ctx.paper_repo.add_project_file(project_id=project, **vars(saved))
    ctx.paper_repo.save_question_image(project_id="p", question_id=qid, file_id=file_id)
    return saved


def test_only_current_project_question_illustrations_reach_engine_and_preview(site):
    ctx, client, headers = site
    url = PROJECT + "/question-variants"
    ctx.paper_repo.create_project(project_id="other", title="x", subject="", grade="", created_by=3)
    ctx.paper_repo.save_questions(project_id="p", questions=[
        dict(question_id="Q1", content="如图，求阴影面积。![](../../fake)", question_type="solve"),
        dict(question_id="Q2", content="子题", parent_question_id="Q1", question_type="solve")])
    digest = client.get(PROJECT + "/review", headers=headers).get_json()["data"]["questions"][0]["source_hash"]
    add_figure(ctx, project="other")
    add_figure(ctx, category="answer_key_files")
    add_figure(ctx, qid="Q3")
    add_figure(ctx, qid="Q2")
    body = dict(question_id="Q1", request_id="project-figure")
    assert client.post(url, headers=headers, json=dict(body, expected_source_hash=digest)).status_code == 409
    job_id = client.post(url, headers=headers, json=body).get_json()["data"]["job_id"]
    path = f"{BASE}/{job_id}"
    service = ctx.question_variant_service
    assert service.process_next_queued_job()
    assert len(service.engine.figures) == 1 and service.engine.figures[0].startswith("data:image/png;base64,")
    data = client.get(path, headers=headers).get_json()["data"]
    assert "base64" not in str(data) and "../../fake" not in str(data)
    assert data["project_figure_urls"] == [path + "/figures/0"]
    assert client.get(path + "/figures/0", headers=headers).mimetype == "image/png"
    assert client.get(path + "/figures/0").status_code == 401
    assert client.get(path + "/figures/1", headers=headers).status_code == 404
    retry = client.post(path + "/retry", headers=headers, json={
        "request_id": "revised", "question": dict(data["result"]["source"]["question"], stem="如图，边长 2，求面积。")})
    assert retry.status_code == 202 and service.process_next_queued_job()
    assert len(service.engine.figures) == 1
    ctx.paper_repo.delete_question_images("p")
    assert client.get(path + "/figures/0", headers=headers).status_code == 404


def test_retry_legacy_figure_job_only_restores_attachments_for_unchanged_source(site):
    ctx, client, headers = site
    add_figure(ctx)
    service = ctx.question_variant_service
    old = dict(number="Q1", question_count=1, original_answer=None, issues=[],
               figure_refs=[], requires_unreadable_figure=True,
               question=dict(type="解答题", stem="审定内容\n![](images/old.jpg)", options=[], subquestions=[]))
    job = service.submit(actor_user_id=2, request_id="old", payload={"source": old},
                         project_id="p", question_id="Q1")
    service.engine.outcome = "needs_review"
    assert service.process_next_queued_job()
    url = f"{BASE}/{job['job_id']}/retry"
    for key, count in (("retry-old", 1), ("changed", 0)):
        response = client.post(url, headers=headers, json={"request_id": key})
        assert response.status_code == 202
        payload = service.repo.get_job(response.get_json()["data"]["job_id"])["payload"]
        assert len(payload.get("figure_ids", [])) == count
        assert payload["source"]["figure_refs"]
        assert payload["source"]["question"]["stem"] == "审定内容"
        ctx.paper_repo.save_questions(project_id="p", questions=[
            dict(question_id="Q1", content="新题面", question_type="solve")])


def test_project_snapshot_export_and_replay(site):
    ctx, client, headers = site
    url = PROJECT + "/question-variants"
    reviewed = client.get(PROJECT + "/review", headers=headers).get_json()["data"]["questions"][0]
    assert reviewed["variant_question"]["stem"] == "审定内容"
    body = dict(question_id="Q1", request_id="project", expected_source_hash=reviewed["source_hash"])
    assert client.post(url, headers=headers, json=dict(body, expected_source_hash="old")).status_code == 409
    first = client.post(url, headers=headers, json=body)
    assert first.status_code == 202
    job_id = first.get_json()["data"]["job_id"]
    assert client.post(url, headers=headers, json=body).get_json()["data"]["job_id"] == job_id
    path = f"{BASE}/{job_id}"
    assert client.get(path + "/export", headers=headers).status_code == 409
    ctx.paper_repo.save_questions(project_id="p", questions=[
        dict(question_id="Q1", content="后来的编辑", question_type="fill")])
    assert ctx.question_variant_service.process_next_queued_job()
    data = client.get(path, headers=headers).get_json()["data"]
    assert data["can_export"] and data["result"]["source"]["question"]["stem"] == "审定内容"
    assert "payload" not in data and "config" not in data
    assert client.get(path + "/export?format=json", headers=headers).get_json()["status"] == "passed"
    assert client.get(path + "/export?format=md", headers=headers).data.decode() == "新题"
    assert client.get(path + "/export?format=html", headers=headers).status_code == 400
    artifact = ctx.storage.root / "question_variants" / job_id / "run_1" / "result.json"
    artifact.write_text('{"status":"passed","candidate_attempt":2}', encoding="utf-8")
    assert not client.get(path, headers=headers).get_json()["data"]["can_export"]
    assert client.get(path + "/export", headers=headers).status_code == 409
    assert ctx.paper_repo.get_project("p")["status"] == "ready"
    assert ctx.analysis_service.repo.list_jobs(limit=10) == []
    assert client.delete(PROJECT, headers=headers).status_code == 200
    assert client.get(path, headers=headers).status_code == 404


def test_project_gate_disabled_mode_and_image_cleanup(site, monkeypatch):
    ctx, client, headers = site
    url = PROJECT + "/question-variants"
    body = dict(question_id="Q1", request_id="key")
    ctx.paper_repo.create_project(project_id="other", title="x", subject="", grade="", created_by=3)
    assert client.post(url.replace("/p/", "/other/"), headers=headers, json=body).status_code == 403
    assert client.post(url, headers=headers, json=dict(body, question_id="Q9")).status_code == 400
    ctx.state_service.transition("p", "recognizing", actor_user_id=2)
    assert client.post(url, headers=headers, json=body).status_code == 409
    monkeypatch.setattr(ctx.question_variant_service.engine, "snapshot", lambda: {"configuration_error": True})
    assert upload(client, headers).status_code == 503
    assert not list(ctx.storage.root.rglob("*.png"))
    from dataclasses import replace
    ctx.settings = replace(ctx.settings, q2q_enabled=False)
    assert upload(client, headers).get_json()["error"]["code"] == "Q2Q_DISABLED"
    assert client.get(BASE, headers=headers).status_code == 200


def test_image_validation_permissions_and_replay(site):
    ctx, client, headers = site
    assert client.get(BASE).status_code == 401
    assert client.post(BASE, headers=headers, data={
        "image": (io.BytesIO(b"bad"), "q.png"), "request_id": "1"}).status_code == 400
    admin = auth(client, "admin")
    job_id = upload(client, admin).get_json()["data"]["job_id"]
    assert upload(client, admin).get_json()["data"]["job_id"] == job_id
    assert upload(client, admin, color="blue").status_code == 409
    assert len(list(ctx.storage.root.rglob("*.png"))) == 1
    path = f"{BASE}/{job_id}"
    assert client.get(path + "/image", headers=admin).mimetype == "image/png"
    assert client.get(BASE, headers=headers).get_json()["data"]["items"] == []
    for suffix in ["", "/image", "/export"]:
        assert client.get(path + suffix, headers=headers).status_code == 403
    assert client.post(path + "/retry", headers=headers, json={"request_id": "x"}).status_code == 403


def test_nonpassing_candidate_cannot_be_exported_and_edit_is_a_new_job(site):
    ctx, client, headers = site
    service = ctx.question_variant_service
    service.engine.outcome = "needs_review"
    job_id = upload(client, headers).get_json()["data"]["job_id"]
    path = f"{BASE}/{job_id}"
    assert service.process_next_queued_job()
    data = client.get(path, headers=headers).get_json()["data"]
    assert data["can_retry"] and not data["can_export"]
    assert client.get(path + "/export?format=json", headers=headers).status_code == 409
    edit = {"type": "解答题", "stem": "改正", "options": [], "subquestions": []}
    body = {"request_id": "retry", "question": edit}
    retried = client.post(path + "/retry", headers=headers, json=body).get_json()["data"]["job_id"]
    assert retried != job_id
    service.engine.outcome = "passed"
    assert service.process_next_queued_job()
    revised = client.get(f"{BASE}/{retried}", headers=headers).get_json()["data"]
    assert revised["result"]["source"]["question"] == edit and revised["can_export"]
    assert client.get(path + "/export", headers=headers).status_code == 409
