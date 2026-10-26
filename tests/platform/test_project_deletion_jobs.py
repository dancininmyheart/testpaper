from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from test_project_commands import platform, ready

from backend.domain.errors import ProjectConflict
from backend.infrastructure.db import Database
from backend.infrastructure.repositories import AnalysisRepository, PaperRepository


def test_delete_and_claim_on_two_connections_never_leave_orphan_running(platform):
    ctx, client, headers = platform
    ready(ctx)
    job_id = client.post("/api/v1/paper-projects/p/stage/generate-answers", headers=headers).get_json()["data"]["job_id"]
    other = Database(ctx.db.path)
    jobs = AnalysisRepository(other)
    barrier = Barrier(2)
    def claim():
        barrier.wait()
        return jobs.claim_next_queued_job()
    def delete():
        barrier.wait()
        try:
            return ctx.paper_service.delete_project(project_id="p", actor_user_id=2)
        except ProjectConflict:
            return False
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.submit(claim), pool.submit(delete)
            claimed, deleted = first.result(), second.result()
        if claimed:
            assert not deleted
            assert ctx.paper_repo.get_project("p") is not None
        else:
            assert deleted
            assert jobs.get_job(job_id)["status"] == "canceled"
    finally:
        other.close()


def test_delete_keeps_analysis_result_and_approved_review(platform):
    ctx, _, _ = platform
    jobs = ctx.analysis_service.repo
    jobs.create_job(job_id="history", student_id="S1", input_mode="pre_split_questions", payload={}, created_by=2, paper_project_id="p")
    jobs.save_job_result(job_id="history", result={"sentinel": "original report"})
    jobs.mark_job_succeeded("history", stage_logs=[])
    from backend.infrastructure.repositories import AnalysisReviewRepository
    reviews = AnalysisReviewRepository(ctx.db)
    reviews.approve_job(job_id="history", project_id="p", student_id="S1", reviewed_by=2)
    before_result = dict(ctx.db.query_one("SELECT * FROM analysis_results WHERE job_id='history'"))
    before_review = dict(ctx.db.query_one("SELECT * FROM analysis_job_reviews WHERE job_id='history'"))
    assert ctx.paper_service.delete_project(project_id="p", actor_user_id=2)
    assert dict(ctx.db.query_one("SELECT * FROM analysis_results WHERE job_id='history'")) == before_result
    assert dict(ctx.db.query_one("SELECT * FROM analysis_job_reviews WHERE job_id='history'")) == before_review
