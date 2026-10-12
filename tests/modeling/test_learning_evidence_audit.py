import hashlib
import json
import sqlite3

import pytest


def test_audit_is_scoped_read_only_and_does_not_export_answer_text(tmp_path):
    from tools.audit_learning_evidence import audit_database
    path = tmp_path / "app.db"
    connection = sqlite3.connect(path)
    connection.executescript("CREATE TABLE analysis_jobs(job_id TEXT, student_id TEXT, created_by INTEGER, created_at TEXT); CREATE TABLE analysis_results(job_id TEXT, result_json TEXT);")
    report = {"answer_key_source": "uploaded",
              "reference_answers": [{"question_id": "Q1", "reference_final_answer": "x+1^2", "source": "generated"}],
              "answer_trace": [{"question_id": "Q1", "student_answer_text": "(x+1)^2", "is_correct": True,
                                "correctness": {"by_answer_key": True, "reference_source": "uploaded"}}]}
    for owner, student in [(1, "S1"), (1, "S2"), (2, "S1")]:
        job = f"job-{owner}-{student}"
        connection.execute("INSERT INTO analysis_jobs VALUES(?,?,?,?)", (job, student, owner, "2026-01-01"))
        connection.execute("INSERT INTO analysis_results VALUES(?,?)", (job, json.dumps(report)))
    connection.commit()
    connection.close()
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    result = audit_database(path, owner_user_id=1, student_ids=["S1"])
    assert result["records_scanned"] == 1
    assert {item["job_id"] for item in result["findings"]} == {"job-1-S1"}
    rules = {item["rule"] for item in result["findings"]}
    assert "legacy_math_collision" in rules
    assert "reference_origin_mismatch" in rules
    assert "(x+1)^2" not in json.dumps(result)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before
    assert result["read_only"] is True


def test_audit_missing_database_does_not_create_it(tmp_path):
    from tools.audit_learning_evidence import audit_database
    path = tmp_path / "missing.db"
    with pytest.raises(FileNotFoundError):
        audit_database(path, owner_user_id=1)
    assert not path.exists()


def test_audit_requires_an_explicit_valid_owner(tmp_path):
    from tools.audit_learning_evidence import audit_database
    with pytest.raises(ValueError):
        audit_database(tmp_path / "missing.db", owner_user_id=0)
