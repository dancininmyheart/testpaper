import pytest

from backend.application.audit_service import AuditService
from backend.application.paper_service import PaperService
from backend.application.project_state_service import ProjectStateService
from backend.domain.errors import ProjectConflict
from backend.infrastructure.db import Database
from backend.infrastructure.repositories import AuditRepository, PaperRepository
from backend.infrastructure.storage import LocalFileStorage


@pytest.fixture
def reference_service(tmp_path):
    db = Database(tmp_path / "app.db")
    repo = PaperRepository(db)
    audit = AuditService(AuditRepository(db))
    state = ProjectStateService(paper_repo=repo, audit_service=audit)
    service = PaperService(paper_repo=repo, storage=LocalFileStorage(tmp_path / "storage"), audit=audit, state_service=state)
    repo.create_project(project_id="p", title="paper", subject="math", grade="8", created_by=1)
    state.transition("p", "extracting", actor_user_id=1)
    state.transition("p", "review_questions", actor_user_id=1)
    state.transition("p", "review_answers", actor_user_id=1)
    repo.save_reference_answers(project_id="p", answers=[
        {"question_id": "Q1", "sub_question_id": "1", "final_answer": "2", "source": "uploaded"},
        {"question_id": "Q1", "sub_question_id": "2", "final_answer": "3", "source": "generated_fallback"},
    ])
    yield db, repo, service
    db.close()


def test_sibling_answers_keep_identity_and_upsert_preserves_row_id(reference_service):
    _, repo, _ = reference_service
    answers = repo.get_reference_answers("p")
    assert len(answers) == 2
    original = answers[0]["id"]
    repo.save_reference_answers(project_id="p", answers=[dict(answers[0], final_answer="4")])
    assert repo.get_reference_answers("p")[0]["id"] == original
    assert repo.get_reference_answers("p")[1]["final_answer"] == "3"


def test_reference_approval_is_bound_to_content_and_rolls_back_on_stale_manifest(reference_service):
    db, repo, service = reference_service
    expected = repo.reference_manifest_hash("p")
    first = repo.get_reference_answers("p")[0]
    repo.save_reference_answers(project_id="p", answers=[dict(first, final_answer="different")])
    with pytest.raises(ProjectConflict):
        service.approve_reference_answers(project_id="p", actor_user_id=1, expected_manifest_hash=expected)
    assert repo.get_project("p")["status"] == "review_answers"
    assert all(a["review_status"] == "unreviewed" for a in repo.get_reference_answers("p"))
    service.approve_reference_answers(project_id="p", actor_user_id=1,
                                      expected_manifest_hash=repo.reference_manifest_hash("p"))
    assert repo.get_project("p")["status"] == "ready"
    assert all(a["review_status"] == "approved" for a in repo.get_reference_answers("p"))
    approved = repo.get_reference_answers("p")[0]
    repo.save_reference_answers(project_id="p", answers=[dict(approved, final_answer="new")])
    assert repo.get_reference_answers("p")[0]["review_status"] == "unreviewed"
