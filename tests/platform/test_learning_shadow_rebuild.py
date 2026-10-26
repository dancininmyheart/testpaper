import hashlib
import pytest
from test_student_snapshot_refresh import snapshots
from tools.rebuild_student_snapshots import rebuild_snapshots


def test_shadow_v3_preview_and_application_do_not_mutate_evidence(snapshots):
    path, db, service, states = snapshots
    db.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    report = rebuild_snapshots(path, owner_user_id=2, student_ids=["S001"], model_version="student_state_v3")
    assert report["items"][0]["target_version"] == "student_state_v3"
    assert report["items"][0]["config_hash"]
    assert hashlib.sha256(path.read_bytes()).hexdigest() == digest
    before = [tuple(r) for r in db.query_all("SELECT * FROM approved_report_revisions")]
    applied = rebuild_snapshots(path, owner_user_id=2, student_ids=["S001"], model_version="student_state_v3", apply=True)
    assert applied["updated"] == 1
    assert [tuple(r) for r in db.query_all("SELECT * FROM approved_report_revisions")] == before
    assert states.get_snapshot(student_id="S001", created_by=3)["source_version"] == "student_state_v1"
    with pytest.raises(ValueError, match="shadow-only"):
        rebuild_snapshots(path, owner_user_id=2, student_ids=["S001"], apply=True)


def test_shadow_rebuild_detects_config_change(snapshots):
    path, _, service, states = snapshots
    service.model_version = "student_state_v3"
    current = service.refresh_student_state(student_id="S001", actor_user_id=2)
    current["evidence"]["config_hash"] = "old-config"
    states.save_snapshot(student_id="S001", created_by=2, **{key: current[key] for key in (
        "summary", "mastery", "literacy", "evidence", "source_report_ids", "source_version", "updated_at")})
    preview = rebuild_snapshots(path, owner_user_id=2, student_ids=["S001"], model_version="student_state_v3")
    assert preview["items"][0]["needs_refresh"] is True
