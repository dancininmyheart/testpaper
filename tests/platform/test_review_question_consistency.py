import json

from test_project_commands import platform


def test_both_review_routes_use_approved_content_without_artifacts(platform, tmp_path):
    ctx, client, headers = platform
    repo = ctx.paper_repo
    repo.save_questions(project_id="p", questions=[{
        "question_id": "Q1", "content": "original", "page_index": 0, "skill_tags": ["skill"],
        "parent_question_id": "parent", "options": {"A": "option one"},
        "sub_questions": [{"sub_text": "sub part"}],
        "problem_text_full": "original longer text must not override edits",
    }])
    repo.save_reference_answers(project_id="p", answers=[{"question_id": "Q1", "answer_text": "answer", "source": "generated_fallback"}])
    artifact = tmp_path / "artifacts"
    artifact.mkdir()
    raw = json.dumps([{"question_id": "Q1", "content_markdown": "old artifact"}])
    (artifact / "questions.json").write_text(raw, encoding="utf-8")
    repo.set_mineru_artifact_dir("p", str(artifact))
    for state in ("extracting", "review_questions"):
        ctx.state_service.transition("p", state, actor_user_id=2)
    response = client.post("/api/v1/paper-projects/p/approve-questions", headers=headers,
                           json={"questions": [{"question_id": "Q1", "content": "edited"}]})
    assert response.status_code == 200
    assert (artifact / "questions.json").read_text(encoding="utf-8") == raw
    (artifact / "questions.json").unlink()
    results = [client.get(f"/api/v1/paper-projects/p/{route}", headers=headers) for route in ("review", "mineru-review")]
    assert all(r.status_code == 200 for r in results)
    assert results[0].get_json() == results[1].get_json()
    q = results[0].get_json()["data"]["questions"][0]
    assert q["content"].startswith("edited")
    assert "original" not in q["content"]
    assert "A. option one" in q["content"] and "sub part" in q["content"]
    assert q["parent_question_id"] == "parent"
    assert q["skill_tags"] == ["skill"]
    assert q["reference_answer"]["source"] == "generated_fallback"


def test_approval_rolls_back_edits_when_status_changed(platform):
    import pytest
    from backend.domain.errors import ProjectConflict
    ctx, _, _ = platform
    ctx.paper_repo.save_questions(project_id="p", questions=[{"question_id": "Q1", "content": "original"}])
    with pytest.raises(ProjectConflict):
        ctx.paper_service.approve_questions(project_id="p", updated_questions=[{"question_id": "Q1", "content": "edited"}], actor_user_id=2)
    assert ctx.paper_repo.get_questions("p")[0]["content"] == "original"
