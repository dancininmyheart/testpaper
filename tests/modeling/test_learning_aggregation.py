from copy import deepcopy

from backend.application.learning_aggregation import build_learning_state


def report(project, traces=(), profile=(), when="2026-01-01T00:00:00+00:00"):
    return {"job_id": project, "project_id": project, "observed_at": when, "time_source": "assessment",
            "reviewed_at": when, "result": {"answer_trace_display": list(traces),
                                              "student_profile": {"mastery": list(profile)}}}


def trace(q, score, maximum=10, skills=("K",), **extra):
    return dict(question_id=q, score=score, max_score=maximum, skill_tags=list(skills), **extra)


def state(reports):
    return build_learning_state(student_id="synthetic", reports=reports, as_of="2026-03-01T00:00:00+00:00")


def test_partial_profile_cannot_hide_a_different_skills_observation():
    result = state([report("p", [trace("Q1", 0, skills=("B",))], [{"skill_id": "A", "value": .9}])])
    items = {item["skill_id"]: item for item in result["mastery"]}
    assert items["A"]["value_kind"] == "profile_estimate"
    assert items["B"]["value"] == 0
    assert result["summary"]["weak_skill_count"] == 1
    assert result["summary"]["overall_mastery"] == 0


def test_question_order_is_not_a_learning_trend_and_five_questions_are_not_five_exams():
    rows = [trace(str(i), score) for i, score in enumerate([0, 0, 0, 0, 10])]
    first, second = state([report("p", rows)]), state([report("p", rows[::-1])])
    assert first["mastery"] == second["mastery"]
    item = first["mastery"][0]
    assert item["question_count"] == 5 and item["assessment_count"] == 1
    assert item["confidence"] is None and item["uncertainty"] is None
    assert item["trend"] == "insufficient_evidence"


def test_unrelated_reports_do_not_change_a_skill_and_each_exam_has_one_weight():
    older = report("p1", [trace("Q1", 10)])
    newer = report("p2", [trace(str(i), 0) for i in range(5)], when="2026-02-01T00:00:00+00:00")
    first = state([older, newer])
    extra = [report(str(i), [trace("Q1", 10, skills=("other",))]) for i in range(9)]
    second = state(extra + [older, newer])
    assert first["mastery"][0] == next(i for i in second["mastery"] if i["skill_id"] == "K")
    assert first["mastery"][0]["value"] == .5


def test_missing_candidates_and_profiles_do_not_create_observed_performance():
    result = state([report("p", [trace("Q1", 0, grading_status="missing")], [{"skill_id": "K", "value": .8}])])
    assert result["summary"]["overall_mastery"] is None
    assert result["summary"]["risk_level"] == "unknown"
    assert result["summary"]["strong_skill_count"] == 0


def test_parent_and_child_scores_are_not_counted_twice():
    rows = [trace("Q1", 10), trace("Q1", 0, 5, sub_question_id="1"), trace("Q1", 5, 5, sub_question_id="2")]
    item = state([report("p", rows)])["mastery"][0]
    assert item["value"] == .5 and item["question_count"] == 2
    repeated = state([report("p", rows + [deepcopy(rows[1])])])["mastery"][0]
    assert repeated == item


def test_equal_timestamp_and_late_arrival_have_stable_output():
    reports = [report("a", [trace("Q1", 2)]), report("b", [trace("Q1", 8)])]
    assert state(reports)["mastery"] == state(reports[::-1])["mastery"]


def test_invalid_score_is_excluded_with_a_reason_instead_of_clamped():
    result = state([report("p", [trace("Q1", 20)])])
    assert result["mastery"] == []
    assert result["evidence"]["excluded_observations"][0]["reason"] == "invalid_score"


def test_children_cannot_inherit_parent_scoring_evidence():
    result = state([report("p", [trace("Q1", 5, 5, is_correct=True, grading_status="graded",
        sub_questions=[{"sub_question_id": "a"}, {"sub_question_id": "b"}])])])
    assert result["mastery"] == []
    assert len(result["evidence"]["excluded_observations"]) == 2


def test_invalid_skill_weights_are_explicitly_coarse_attribution():
    result = state([report("p", [trace("Q1", 5, 5, skills=("A", "B"), skill_weights={})])])
    assert all(item["coarse_attribution"] for item in result["mastery"])
