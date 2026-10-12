import math

import pytest

from backend.domain.learning_evidence import canonical_payload_hash, graded_score, reference_source


def test_missing_and_ungradable_candidates_are_not_zero_score_observations():
    assert graded_score({}) is None
    assert graded_score({"grading_status": "missing", "score": 0, "max_score": 10}) is None
    assert graded_score({"grading_status": "ungradable", "score": 8, "max_score": 10}) is None


def test_explicit_blank_score_and_partial_credit_are_valid_observations():
    assert graded_score({"score": 0, "max_score": 10}) == (0, 10, 0)
    assert graded_score({"score": 6, "max_score": 10, "is_correct": False}) == (6, 10, .6)
    assert graded_score({"is_correct": False}) == (0, 1, 0)


@pytest.mark.parametrize("record", [
    {"score": math.nan, "max_score": 10}, {"score": 2, "max_score": 0},
    {"score": 11, "max_score": 10}, {"score": -1, "max_score": 10},
    {"score": True, "max_score": 1}, {"grading_status": "graded"},
    {"grading_status": "invented", "score": 1, "max_score": 1},
])
def test_invalid_measurements_are_rejected_without_silent_clipping(record):
    with pytest.raises(ValueError):
        graded_score(record)


def test_reference_source_does_not_promote_workflow_labels_to_trusted_origins():
    assert reference_source({"source": "paper_project"}) == "legacy_unknown"
    assert reference_source({"reference_source": "generated_fallback", "source": "uploaded"}) == "generated_fallback"
    assert reference_source({"source": "none"}) == "missing"


def test_payload_hash_is_deterministic_and_rejects_non_json_numeric_values():
    assert canonical_payload_hash({"a": 1, "b": [2]}) == canonical_payload_hash({"b": [2], "a": 1})
    assert canonical_payload_hash({"a": 1}) != canonical_payload_hash({"a": 2})
    with pytest.raises(ValueError):
        canonical_payload_hash({"score": math.nan})
