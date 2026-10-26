"""Disposable Flask + React review environment; all model calls are synthetic."""
from __future__ import annotations

import argparse
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import zipfile

from run_isolated_platform_tests import isolated_environment


class ControlledAnalysis:
    def __init__(self, scenario: str):
        self.scenario = scenario
        self.calls = 0

    def run(self, payload):
        from backend.application.workflows import AnalysisWorkflowResult
        self.calls += 1
        if self.scenario in {"answers-slow", "batches-mixed"}:
            time.sleep(2)
        if self.scenario == "answers-failed" and self.calls == 1:
            raise RuntimeError("Synthetic reference answer failure; retry succeeds")
        return AnalysisWorkflowResult(result={
            "student_id": payload.get("student_id", "S001"),
            "question_analysis": [{"question_id": "Q1", "content": "Compute 1 + 1.", "max_score": 2}],
            "reference_answers": [{"question_id": "Q1", "answer_text": f"Synthetic answer {self.calls}: 2", "source": "generated"}],
            "answer_key_source": "generated",
            "answer_trace_display": [{"question_id": "Q1", "problem_text_full": "Compute 1 + 1.", "score": 1, "max_score": 2, "correctness": "partially_correct"}],
        })


class ControlledGeneration:
    def __init__(self, storage, *, fail_first=False):
        self.storage = storage
        self.fail_first = fail_first
        self.calls = 0

    def snapshot_options(self):
        return {"synthetic": True}

    def run_generation(self, *, output_dir: Path, **kwargs):
        self.calls += 1
        if self.fail_first and self.calls == 1:
            raise RuntimeError("Synthetic generation failure; retry succeeds")
        output_dir.mkdir(parents=True, exist_ok=True)
        md = output_dir / "generated_exam.md"
        md.write_text("# Synthetic exam\n\n1. Compute 1 + 1.\n\nAnswer: 2.\n", encoding="utf-8")
        md.with_suffix(".html").write_text("<p>Synthetic exam: 1 + 1 = 2</p>", encoding="utf-8")
        from reportlab.pdfgen import canvas
        pdf = canvas.Canvas(str(md.with_suffix(".pdf")))
        pdf.drawString(72, 720, "Synthetic exam: 1 + 1 = 2")
        pdf.save()
        stamp = time.time() + 1
        os.utime(md.with_suffix(".pdf"), (stamp, stamp))
        return str(md)


def seed(ctx, scenario):
    from backend.application.paper_service import PaperProjectCreateInput
    owner = ctx.db.query_one("SELECT id FROM users WHERE username='teacher'")["id"]
    ctx.auth_service.ensure_default_user(username="review_b", password="review_b_only", role="teacher")
    ctx.student_repo.create_student(student_id="S001", name="Synthetic Student A", grade="8", created_by=owner)
    pid = ctx.paper_service.create_project(request=PaperProjectCreateInput(title="Synthetic Review Project", subject="math", grade="8"), created_by=owner)
    ctx.paper_repo.save_questions(project_id=pid, questions=[{"question_id": "Q1", "content": "Compute 1 + 1.", "max_score": 2, "skill_tags": ["arithmetic"]}])
    ctx.paper_repo.save_reference_answers(project_id=pid, answers=[{"question_id": "Q1", "answer_text": "Old synthetic answer", "source": "generated"}])
    for status in ("extracting", "review_questions", "review_answers"):
        ctx.state_service.transition(pid, status, actor_user_id=owner)
    if scenario == "batches-mixed":
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr("SyntheticStudent/paper.png", b"synthetic bytes")
        for index in range(20):
            batch = ctx.batch_service.create_batch(zip_bytes=archive.getvalue(), created_by=owner)
            if index < 18:
                ctx.analysis_service.repo.mark_job_failed(batch.job_ids[0], error_message="Synthetic terminal batch", stage_logs=[])
    return pid, owner


def _block_external_network(event, args):
    if event == "socket.connect":
        address = args[1]
        if not isinstance(address, tuple) or str(address[0]) not in {"127.0.0.1", "::1", "localhost"}:
            raise RuntimeError("External network is disabled in the review sandbox")


def run_child(args):
    sys.addaudithook(_block_external_network)
    from backend.main import app
    ctx = app.config["ctx"]
    ctx.analysis_service.runner = ControlledAnalysis(args.scenario)
    fake_generation = ControlledGeneration(ctx.storage, fail_first=args.scenario == "generation-failed")
    ctx.paper_generation_service.exam_generation_service = fake_generation
    pid, owner = seed(ctx, args.scenario)
    try:
        if args.smoke:
            client = app.test_client()
            token = client.post("/api/v1/auth/login", json={"username": "teacher", "password": "teacher123"}).get_json()["data"]["token"]
            headers = {"Authorization": f"Bearer {token}"}
            response = client.post(f"/api/v1/paper-projects/{pid}/stage/generate-answers", headers=headers)
            assert response.status_code == 200, response.status_code
            assert ctx.analysis_service.process_next_queued_job()
            if ctx.paper_repo.get_project(pid)["status"] == "error":
                assert client.post(f"/api/v1/paper-projects/{pid}/stage/generate-answers", headers=headers).status_code == 200
                ctx.analysis_service.process_next_queued_job()
            assert ctx.paper_repo.get_project(pid)["status"] == "review_answers"
            ctx.state_service.transition(pid, "ready", actor_user_id=owner)
            assert client.post(f"/api/v1/paper-projects/{pid}/generate-similar-paper", headers=headers).status_code == 200
            ctx.paper_generation_service.process_next_queued_job()
            if ctx.paper_repo.get_project(pid)["status"] == "error":
                assert client.post(f"/api/v1/paper-projects/{pid}/generate-similar-paper", headers=headers).status_code == 200
                ctx.paper_generation_service.process_next_queued_job()
            assert client.get(f"/api/v1/paper-projects/{pid}/generated-paper/content", headers=headers).status_code == 200
            assert client.get(f"/api/v1/paper-projects/{pid}/generated-paper/pdf", headers=headers).status_code == 200
            assert client.post("/api/v1/auth/logout", headers=headers).status_code == 200
            assert client.get("/api/v1/auth/me", headers=headers).status_code == 401
            print("sandbox smoke passed: answer generation, paper/PDF, session revocation", flush=True)
        else:
            ctx.worker.start()
            print(f"Review sandbox: http://127.0.0.1:{args.port}/projects/{pid}/answers", flush=True)
            print("Synthetic accounts: teacher / teacher123; review_b / review_b_only", flush=True)
            print("Ctrl+C stops the sandbox and removes its disposable data.", flush=True)
            app.run(host="127.0.0.1", port=args.port, use_reloader=False, threaded=True)
    finally:
        ctx.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=["answers-slow", "answers-fast", "answers-failed", "batches-mixed", "generation-failed"], default="answers-slow")
    parser.add_argument("--port", type=int, default=8021)
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.child:
        return run_child(args)
    repo = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="testpaper-review-") as directory:
        env = isolated_environment(Path(directory))
        env.update({"DEFAULT_TEACHER_USERNAME": "teacher", "DEFAULT_TEACHER_PASSWORD": "teacher123",
                    "DEFAULT_ADMIN_USERNAME": "admin", "DEFAULT_ADMIN_PASSWORD": "admin123"})
        process = subprocess.Popen([sys.executable, "-B", str(Path(__file__).resolve()), *sys.argv[1:], "--child"], cwd=repo, env=env)
        try:
            return process.wait()
        except KeyboardInterrupt:
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait()
            return 130


if __name__ == "__main__":
    raise SystemExit(main())
