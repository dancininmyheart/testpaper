import io
from test_project_commands import platform, ready


def test_score_review_hash_manual_adjudication_and_conflict(platform):
    ctx, client, headers = platform
    ctx.student_state_service.model_version = "student_state_v3"
    ready(ctx)
    ctx.student_service.repo.create_student(student_id="S", name="Synthetic", grade="8", created_by=2)
    jobs = ctx.analysis_service.repo
    jobs.create_job(job_id="j", student_id="S", input_mode="pre_split_questions", payload={}, created_by=2, paper_project_id="p")
    jobs.save_job_result(job_id="j", result={"answer_trace_display": [
        {"question_id": "Q1", "score": 0, "max_score": 10, "grading_status": "ungradable", "review_required": True, "skill_tags": ["K"]}]})
    jobs.mark_job_succeeded("j", stage_logs=[])
    base = "/api/v1/paper-projects/p/student-runs/j"
    view = client.get(base+"/score-review", headers=headers).get_json()["data"]
    body = {"expected_result_hash": view["result_hash"], "score_overrides": [{"question_id": "Q1", "score": 7, "max_score": 10}]}
    response = client.post(base+"/approve-scores", headers=headers, json=body)
    assert response.status_code == 200, response.get_json()
    corrected = jobs.get_job_result("j")["answer_trace_display"][0]
    assert corrected["score"] == 7 and corrected["grading_status"] == "graded"
    assert corrected["automatic_candidate"]["grading_status"] == "ungradable"
    snapshot = client.get("/api/v1/students/S/state", headers=headers).get_json()["data"]
    assert snapshot["source_version"] == "student_state_v3"
    assert snapshot["summary"]["overall_mastery"] == .7
    timeline = client.get("/api/v1/students/S/timeline", headers=headers).get_json()["data"]
    assert timeline["source_version"] == "student_state_v3"
    assert timeline["items"][-1]["summary"] == snapshot["summary"]
    assert client.post(base+"/approve-scores", headers=headers, json=body).status_code == 409
    assert client.post(base+"/approve-scores", headers=headers, json=[1]).status_code == 400


def test_assessment_time_is_captured_and_invalid_time_cannot_publish(platform):
    ctx, client, headers = platform
    ready(ctx)
    ctx.student_service.repo.create_student(student_id="S", name="Synthetic", grade="8", created_by=2)
    def post(when):
        return client.post("/api/v1/paper-projects/p/analyze-answer-sheet", headers=headers,
            data={"student_id": "S", "assessment_time": when, "answer_sheet_files": (io.BytesIO(b"synthetic"), "s.png")})
    assert post("invalid").status_code == 400
    assert post("2026-01-01T08:00:00").status_code == 400
    assert post("9999-12-31T23:59:59-02:00").status_code == 400
    assert ctx.analysis_service.repo.list_jobs(limit=10) == []
    response = post("2026-01-01T08:00:00+08:00")
    assert response.status_code == 200
    payload = ctx.analysis_service.repo.get_job(response.get_json()["data"]["job_id"])["payload"]
    assert payload["assessment_time"] == "2026-01-01T00:00:00+00:00"
    assert payload["submission_time"]


def test_project_score_approval_applies_same_manual_contract(platform):
    ctx, client, headers = platform
    ready(ctx)
    ctx.state_service.transition("p", "recognizing", actor_user_id=2)
    ctx.paper_service.save_score_review_data(project_id="p", actor_user_id=2, data={"answer_trace_display": [
        {"question_id": "Q1", "score": 0, "max_score": 2, "grading_status": "ungradable"}]})
    base = "/api/v1/paper-projects/p"
    digest = client.get(base+"/score-review", headers=headers).get_json()["data"]["result_hash"]
    wrong = {"expected_result_hash": "stale", "score_overrides": [{"question_id": "Q1", "score": 1, "max_score": 2}]}
    assert client.post(base+"/approve-scores", headers=headers, json=wrong).status_code == 409
    assert ctx.paper_repo.get_project("p")["status"] == "review_scores"
    wrong["expected_result_hash"] = digest
    assert client.post(base+"/approve-scores", headers=headers, json=wrong).status_code == 200
    assert ctx.paper_service.get_final_report("p")["answer_trace_display"][0]["score"] == 1
    assert ctx.paper_repo.get_project("p")["status"] == "completed"
