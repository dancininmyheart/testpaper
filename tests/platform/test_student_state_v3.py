from backend.application.student_state_service import StudentTimelineService
from test_student_snapshot_refresh import snapshots


def test_v3_snapshot_and_timeline_share_the_full_history(snapshots):
    _, _, service, _ = snapshots
    service.model_version = "student_state_v3"
    refreshed = service.refresh_student_state(student_id="S001", actor_user_id=2)
    assert refreshed["source_version"] == "student_state_v3"
    assert all(i["confidence"] is None for i in refreshed["mastery"])
    timeline = StudentTimelineService(student_repo=service.student_repo, review_repo=service.review_repo, state_service=service)
    assert timeline.get_student_timeline(student_id="S001", actor_user_id=2)["source_version"] == "student_state_v3"
    all_points = timeline.get_student_timeline(student_id="S001", actor_user_id=2, limit=12)["items"]
    tail = timeline.get_student_timeline(student_id="S001", actor_user_id=2, limit=1)["items"]
    assert tail == all_points[-1:]
    assert tail[0]["summary"]["overall_mastery"] == refreshed["summary"]["overall_mastery"]
    assert all_points[0]["delta"]["overall_mastery"] is None
    assert all_points[1]["delta"]["comparison_status"] == "not_comparable"


def test_v3_config_mismatch_refreshes_snapshot(snapshots):
    _, _, service, states = snapshots
    service.model_version = "student_state_v3"
    first = service.refresh_student_state(student_id="S001", actor_user_id=2)
    changed = dict(first["evidence"], config_hash="stale")
    states.save_snapshot(student_id="S001", created_by=2, summary=first["summary"], mastery=first["mastery"],
                         literacy=[], evidence=changed, source_report_ids=first["source_report_ids"],
                         source_version="student_state_v3", updated_at="old")
    current = service.get_student_state(student_id="S001", actor_user_id=2)
    assert current["evidence"]["config_hash"] != "stale"
