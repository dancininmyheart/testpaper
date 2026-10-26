from test_project_commands import platform, ready


def test_interrupted_earlier_student_can_retry_after_newer_student_succeeded(platform):
    ctx, client, headers = platform
    ready(ctx)
    for student in ("S1", "S2"):
        ctx.student_repo.create_student(student_id=student, name=student, grade="8", created_by=2)
    job_ids = ctx.project_command_service.analyze_students(
        project_id="p", actor_user_id=2, student_ids=["S1", "S2"],
        answer_sheet_files=[("answer.png", b"synthetic answer", "image/png")],
    )
    ctx.analysis_service.repo.claim_next_queued_job()
    ctx.analysis_service.repo.claim_next_queued_job()
    ctx.analysis_service.repo.mark_job_succeeded(job_ids[1], stage_logs=[])
    assert ctx.analysis_service.recover_stale_running_jobs() == 1
    assert ctx.paper_repo.get_project("p")["status"] == "error"
    response = client.post(f"/api/v1/analysis/jobs/{job_ids[0]}/retry", headers=headers)
    assert response.status_code == 200
    assert ctx.analysis_service.get_job(job_ids[0])["status"] == "queued"
    assert ctx.analysis_service.get_job(job_ids[1])["status"] == "succeeded"
    assert ctx.paper_repo.get_project("p")["status"] == "recognizing"
