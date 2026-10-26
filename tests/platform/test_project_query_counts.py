import json
import statistics
from time import perf_counter

import pytest

from test_project_commands import platform


@pytest.mark.parametrize("count", [50, 200])
def test_project_listing_uses_constant_queries(platform, count):
    ctx, _, _ = platform
    repo = ctx.paper_repo
    with ctx.db.transaction():
        for index in range(count):
            pid = f"project-{index}"
            repo.create_project(project_id=pid, title=pid, subject="math", grade="8", created_by=2)
            repo.save_questions(project_id=pid, questions=[{"question_id": f"Q{x}", "content": "large" * 1000} for x in range(3)])
            repo.save_reference_answers(project_id=pid, answers=[{"question_id": "Q0", "answer_text": "answer"}])
    sql = []
    original = ctx.db.query_all
    def trace(query, parameters=()):
        sql.append(query)
        return original(query, parameters)
    ctx.db.query_all = trace
    timings = []
    for _ in range(5):
        sql.clear()
        started = perf_counter()
        views = ctx.paper_service.list_projects(role="teacher", user_id=2, limit=count)
        timings.append((perf_counter() - started) * 1000)
        assert len(sql) <= 3
        assert len(views) == count
        assert all(v.question_count == 3 and v.reference_answer_count == 1 for v in views)
    print(json.dumps({"projects": count, "sql": len(sql), "response_bytes": len(json.dumps([v.__dict__ for v in views]).encode()),
                      "median_ms": round(statistics.median(timings), 3), "max_ms": round(max(timings), 3)}))


def test_authorization_does_not_load_question_or_report_json(platform, monkeypatch):
    ctx, client, headers = platform
    def forbidden(*args, **kwargs):
        raise AssertionError("authorization loaded full project view")
    monkeypatch.setattr(ctx.paper_service, "get_project", forbidden)
    assert client.get("/api/v1/paper-projects/p/files", headers=headers).status_code == 200
