import hashlib
import json
import sqlite3

import pytest

from backend.application.learning_model_candidates import build_prediction_samples, evaluate_models, fit_models, split_samples
from tools.export_learning_evaluation import export_database


def revision(student="s1", project="p1", day=1, correct=True, reviewed_day=None, revision_number=1):
    return {"student_key": student, "assessment_key": project, "attempt_key": f"{student}:{project}:q1",
            "revision": revision_number, "prediction_time": f"2026-01-{day:02d}T00:00:00+00:00",
            "available_at": f"2026-01-{reviewed_day or day:02d}T01:00:00+00:00",
            "skills": ["algebra"], "reference_source": "uploaded", "ratio": float(correct),
            "correct": correct, "label_source": "teacher_approved_report"}


def test_future_revision_and_same_assessment_do_not_leak_into_features():
    records = [revision(day=1, correct=False), revision(day=1, correct=True, reviewed_day=9, revision_number=2),
               revision(project="p2", day=3), revision(project="p2", day=3)]
    samples = build_prediction_samples(records)
    assert len(samples) == 2
    assert samples[1]["history_index"] == 0
    assert samples[1]["history_count"] == 1
    assert samples[0]["history_index"] is None


def test_splits_group_students_and_assessments():
    samples = build_prediction_samples([revision(student=f"s{i}", project=f"p{i}", day=i) for i in range(1, 9)])
    for mode, key in [("student", "student_key"), ("chronological", "assessment_key"), ("paper", "assessment_key")]:
        train, test = split_samples(samples, mode=mode, train_fraction=0.5)
        assert train and test
        assert {x[key] for x in train}.isdisjoint(x[key] for x in test)
    train, test = split_samples(samples, mode="chronological", train_fraction=0.5)
    assert max(x["prediction_time"] for x in train) < min(x["prediction_time"] for x in test)


def test_models_fit_training_only_and_b1_is_monotonic():
    train = [{**revision(project=f"p{i}", day=i+1, correct=i > 3), "history_index": i / 8,
              "history_count": i, "successes": i, "failures": 8-i, "gap_days": 1} for i in range(8)]
    fitted = fit_models(train)
    before = json.dumps(fitted, sort_keys=True)
    test = [{**train[0], "correct": True}, {**train[-1], "correct": False}]
    report = evaluate_models(fitted, test)
    assert json.dumps(fitted, sort_keys=True) == before
    assert fitted["B1"]["weights"][1] >= 0
    assert set(report["models"]) == {"B0", "B1", "B2"}
    assert report["models"]["B1"]["log_loss"] >= 0
    assert report["conclusion"] == "not_established"
    assert report["models"]["B0"]["sample_count"] == 2


def test_export_is_scoped_immutable_and_keeps_reliability_target_separate(tmp_path):
    database = tmp_path / "source.db"
    conn = sqlite3.connect(database)
    conn.executescript("""CREATE TABLE analysis_jobs(job_id TEXT,created_by INTEGER,student_id TEXT,status TEXT);
        CREATE TABLE approved_report_revisions(revision_id INTEGER,job_id TEXT,revision INTEGER,project_id TEXT,
        student_id TEXT,reviewed_by INTEGER,reviewed_at TEXT,evidence_json TEXT,payload_json TEXT,evidence_hash TEXT,
        source_result_hash TEXT,observed_at TEXT,time_source TEXT);""")
    answer = {"question_id": "Q1", "student_answer_text": "PRIVATE ANSWER", "grading_status": "graded",
              "score": 0, "max_score": 5, "is_correct": False, "skill_tags": ["algebra"],
              "grading_candidates": {"score": 5, "max_score": 5, "is_correct": True},
              "automatic_candidate": {"score": 0, "max_score": 5, "is_correct": False},
              "manual_review": {"review_status": "approved", "review_id": "r", "score": 0, "max_score": 5},
              "correctness": {"reference_source": "uploaded"}}
    for owner in (1, 2):
        job = f"j{owner}"
        conn.execute("INSERT INTO analysis_jobs VALUES(?,?,?,?)", (job, owner, "same-number", "succeeded"))
        conn.execute("INSERT INTO approved_report_revisions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (owner, job, 1, f"p{owner}", "same-number", owner, "2026-01-02T00:00:00Z",
                      json.dumps({"answer_trace_display": [answer]}), "{}", "hash", "hash", "2026-01-01T00:00:00Z", "exam"))
    conn.execute("INSERT INTO analysis_jobs VALUES('legacy',1,'same-number','succeeded')")
    conn.commit()
    conn.close()
    before = hashlib.sha256(database.read_bytes()).hexdigest()
    exported = export_database(database, owner_user_id=1, student_ids=["same-number"])
    assert len(exported["observations"]) == 1
    assert exported["excluded"]["legacy_without_frozen_revision"] == 1
    assert exported["observations"][0]["correct"] is False
    assert exported["grading_reliability"][0]["agrees"] is True
    assert "PRIVATE ANSWER" not in json.dumps(exported)
    assert "same-number" not in json.dumps(exported)
    assert hashlib.sha256(database.read_bytes()).hexdigest() == before


def test_export_never_creates_missing_database(tmp_path):
    with pytest.raises(FileNotFoundError):
        export_database(tmp_path / "absent.db", owner_user_id=1)
    assert not (tmp_path / "absent.db").exists()


def test_late_reviewed_training_label_is_not_available_at_fit_time():
    from backend.application.learning_model_candidates import prepare_evaluation_split
    observations = [revision(project="p1", day=1, reviewed_day=9), revision(project="p2", day=2),
                    revision(project="p3", day=5), revision(project="p4", day=6)]
    train, test = prepare_evaluation_split(observations, train_fraction=0.5)
    assert [r["assessment_key"] for r in train] == ["p2"]
    assert {r["assessment_key"] for r in test} == {"p3", "p4"}


def test_history_uses_score_mass_and_does_not_double_count_repeated_skills():
    first = {**revision(day=1, correct=False), "score": 0, "max_score": 5, "skills": ["algebra", "algebra"]}
    second = {**revision(day=1), "attempt_key": "s1:p1:q2", "score": 10, "max_score": 10}
    target = revision(project="p2", day=3)
    result = build_prediction_samples([first, second, target])[-1]
    assert result["history_index"] == pytest.approx(2/3)
    assert result["history_count"] == 2
    assert result["assessment_count"] == 1


def test_latest_empty_revision_retracts_old_observations():
    first = {**revision(day=1), "revision_key": "v1"}
    target = {**revision(project="p2", day=5), "revision_key": "v3"}
    manifests = [{**first}, {**first, "revision_key": "v2", "available_at": "2026-01-03T00:00:00+00:00"}, {**target}]
    samples = build_prediction_samples([first, target], assessment_revisions=manifests)
    assert len(samples) == 1
    assert samples[0]["history_count"] == 0


def test_invalid_manual_and_automatic_scores_are_not_fabricated():
    from backend.application.learning_model_candidates import grading_reliability_metrics
    result = grading_reliability_metrics([
        {"attempt_key": "a", "revision": 1, "automatic_ratio": None, "teacher_ratio": 0, "agrees": None},
        {"attempt_key": "b", "revision": 1, "automatic_ratio": 1, "teacher_ratio": 0, "agrees": False},
        {"attempt_key": "c", "revision": 1, "automatic_ratio": 0, "teacher_ratio": 0, "agrees": True}])
    assert result["rejection_rate"] == pytest.approx(1/3)
    assert result["false_correct_rate"] == 1
    assert result["agreement"] == 0.5


def test_evaluation_cli_hash_and_output_are_reproducible(tmp_path, capsys):
    from backend.domain.learning_evidence import canonical_payload_hash
    from tools.evaluate_learning_models import main
    dataset = {"observations": [revision(student=f"s{i}", project=f"p{i}", day=i, correct=i % 2 == 0)
                                for i in range(1, 9)], "grading_reliability": []}
    dataset["dataset_hash"] = canonical_payload_hash(dataset)
    source = tmp_path / "export.json"
    source.write_text(json.dumps(dataset), encoding="utf-8")
    assert main(["--input", str(source)]) == 0
    first = capsys.readouterr().out
    assert main(["--input", str(source)]) == 0
    assert capsys.readouterr().out == first
    result = json.loads(first)
    assert result["deployment_enabled"] is False
    dataset["observations"][0]["correct"] = not dataset["observations"][0]["correct"]
    source.write_text(json.dumps(dataset), encoding="utf-8")
    with pytest.raises(ValueError, match="hash mismatch"):
        main(["--input", str(source)])


def test_paper_split_rebuilds_training_without_held_out_labels():
    from backend.application.learning_model_candidates import prepare_evaluation_split
    observations = [revision(project="p2", day=1, correct=True), revision(project="p1", day=3, correct=False)]
    contaminated = build_prediction_samples(observations)
    assert contaminated[1]["history_index"] == 1
    with pytest.raises(ValueError, match="history"):
        split_samples(contaminated, mode="paper", train_fraction=0.5)
    train, test = prepare_evaluation_split(observations, mode="paper", train_fraction=0.5)
    assert train[0]["assessment_key"] == "p1"
    assert train[0]["history_index"] is None
    assert test[0]["history_index"] is None
    flipped = [dict(row, correct=not row["correct"], ratio=1-row["ratio"]) if row["assessment_key"] == "p2" else row
               for row in observations]
    other_train, _ = prepare_evaluation_split(flipped, mode="paper", train_fraction=0.5)
    assert fit_models(train) == fit_models(other_train)


@pytest.mark.parametrize("mode", ["chronological", "student", "paper"])
def test_all_splits_freeze_test_history_and_parameters(mode):
    from backend.application.learning_model_candidates import prepare_evaluation_split
    observations = [revision(student="s1" if i < 3 else "s2", project=f"p{i}", day=i, correct=i % 2 == 0)
                    for i in range(1, 5)]
    train, test = prepare_evaluation_split(observations, mode=mode, train_fraction=0.5)
    train_ids = {(row["student_key"], row["attempt_key"]) for row in train}
    test_ids = {(row["student_key"], row["attempt_key"]) for row in test}
    assert all((dependency["student_key"], dependency["attempt_key"]) in train_ids for row in train + test
               for dependency in row["history_dependencies"])
    flipped = [{**row, "correct": not row["correct"], "ratio": 1-row["ratio"]}
               if (row["student_key"], row["attempt_key"]) in test_ids else row for row in observations]
    other_train, _ = prepare_evaluation_split(flipped, mode=mode, train_fraction=0.5)
    assert fit_models(train) == fit_models(other_train)
