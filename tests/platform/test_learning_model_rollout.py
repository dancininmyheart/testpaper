from test_student_snapshot_refresh import snapshots
from backend.application.student_state_service import StudentTimelineService
from backend.config import AppSettings


def test_switch_back_pauses_projection_and_preserves_new_approvals(snapshots):
    _, db, service, states = snapshots
    service.model_version = "student_state_v3"
    verified = service.refresh_student_state(student_id="S001", actor_user_id=2)
    service.model_version = "student_state_v2"
    review, state = service.approve_report_and_refresh(job_id="job-3", project_id="project-3", student_id="S001", actor_user_id=2)
    assert review["revision"] == 1
    assert state["summary"] == verified["summary"]
    assert state["evidence"]["model_status"] == "paused"
    assert db.query_one("SELECT COUNT(*) FROM approved_report_revisions")[0] == 3
    timeline = StudentTimelineService(student_repo=service.student_repo, review_repo=service.review_repo, state_service=service)
    assert timeline.get_student_timeline(student_id="S001", actor_user_id=2)["model_status"] == "paused"
    service.model_version = "student_state_v3"
    resumed = service.get_student_state(student_id="S001", actor_user_id=2)
    assert resumed["summary"]["exam_count"] == 3
    assert states.get_snapshot(student_id="S001", created_by=2)["evidence"]["data_version"] == 3


def test_rollout_owner_scope_is_immutable_and_config_is_explicit(snapshots, monkeypatch):
    _, _, service, _ = snapshots
    monkeypatch.setenv("STUDENT_STATE_MODEL", "student_state_v3")
    monkeypatch.setenv("STUDENT_STATE_V3_OWNER_IDS", "2")
    settings = AppSettings.load()
    service.model_version = settings.student_state_model
    service.v3_owner_ids = settings.student_state_v3_owner_ids
    assert service.get_student_state(student_id="S001", actor_user_id=2)["source_version"] == "student_state_v3"
    assert service.get_student_state(student_id="S001", actor_user_id=3)["source_version"] == "student_state_v2"
    assert service.model_version == "student_state_v3"
