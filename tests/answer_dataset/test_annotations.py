"""Synthetic behavior tests for manual answer-annotation validation."""

from __future__ import annotations

from copy import deepcopy

import pytest

from experiments.answer_dataset.annotations import validate_annotations


SCHEMA = "answer_dataset_v1"
ASSET = "asset_" + "a" * 64
OTHER_ASSET = "asset_" + "b" * 64


@pytest.fixture
def manifest():
    def asset(asset_id, digest):
        return {"asset_id": asset_id, "sha256": digest, "width": 100, "height": 80,
                "byte_size": 50, "media_type": "image/png", "source_kinds": ["answer_crop"],
                "source_ids": ["synthetic"]}
    return {"schema_version": SCHEMA, "assets": [asset(ASSET, "a" * 64), asset(OTHER_ASSET, "b" * 64)],
            "summary": {"unique_assets": 2}}


@pytest.fixture
def document():
    text = "−4，单位cm。😀"
    return {
        "schema_version": SCHEMA, "synthetic": True, "phase": "adjudicated", "annotator_id": "judge",
        "source_annotations": {"a_sha256": "c" * 64, "b_sha256": "d" * 64,
                               "annotator_a": "reader_a", "annotator_b": "reader_b", "decision": "agreed"},
        "samples": [{
            "sample_id": "sample_1", "student_group": "student_1", "template_group": "template_1",
            "split": "dev", "evaluation_scope": "crop", "asset_ids": [ASSET],
            "source_role_confirmed": True, "grouping_confirmed": True,
            "privacy_status": "approved", "review_status": "adjudicated",
            "question_scope": [{"question_id": "Q1", "sub_question_id": None}],
            "answers": [{"question_id": "Q1", "sub_question_id": None, "status": "answered",
                         "student_answer_text": text,
                         "regions": [{"asset_id": ASSET, "bbox": [0, 0, 50, 40], "text": text[:3], "start": 0, "end": 3},
                                     {"asset_id": ASSET, "bbox": [10, 40, 100, 80], "text": text[3:], "start": 3, "end": len(text)}],
                         "notes": ""}], "notes": "",
        }],
    }


def codes(result):
    return {item["code"] for item in result["errors"]}


def test_ready_synthetic_document_is_structurally_valid_but_not_proof_of_humans(manifest, document):
    result = validate_annotations(document, manifest, require_ready=True)
    assert result["valid"], result["errors"]
    assert result["errors"] == []
    assert result["summary"]["synthetic"] is True
    assert result["summary"]["ready"] is True
    assert result["summary"]["sample_count"] == 1
    assert result["summary"]["region_count"] == 2
    warning_codes = {item["code"] for item in result["warnings"]}
    assert "human_independence_not_verifiable" in warning_codes
    assert "visual_region_content_not_verified" in warning_codes


def test_empty_null_work_template_is_valid_draft_but_never_ready(manifest, document):
    document.update(phase="independent_a", annotator_id=None, source_annotations=None)
    sample = document["samples"][0]
    sample.update(sample_id=None, student_group=None, template_group=None, split="unassigned",
                  source_role_confirmed=False, grouping_confirmed=False,
                  privacy_status="pending_review", review_status="pending", question_scope=[], answers=[])
    draft = validate_annotations(document, manifest)
    assert draft["valid"], draft["errors"]
    assert draft["warnings"]
    assert not draft["summary"]["ready"]
    ready = validate_annotations(document, manifest, require_ready=True)
    assert not ready["valid"]
    assert ready["errors"]


@pytest.mark.parametrize("field,value", [
    ("sample_id", ""), ("student_group", 2), ("template_group", []), ("split", "train"),
    ("privacy_status", "yes"), ("review_status", "done"), ("evaluation_scope", "whole"),
])
def test_already_filled_invalid_metadata_is_rejected_in_draft(manifest, document, field, value):
    document["samples"][0][field] = value
    assert not validate_annotations(document, manifest)["valid"]


@pytest.mark.parametrize("field", ["sample_id", "student_group", "template_group", "split", "privacy_status", "review_status", "evaluation_scope"])
def test_null_sample_metadata_is_only_a_draft_warning(manifest, document, field):
    document["samples"][0][field] = None
    assert validate_annotations(document, manifest)["valid"]
    assert not validate_annotations(document, manifest, require_ready=True)["valid"]


@pytest.mark.parametrize("field,value", [
    ("schema_version", "answer_dataset_v2"), ("synthetic", "true"),
    ("phase", "complete"), ("annotator_id", ""), ("samples", {}),
])
def test_invalid_document_core_fields_are_errors(manifest, document, field, value):
    document[field] = value
    assert not validate_annotations(document, manifest)["valid"]


def test_empty_dataset_is_draft_only(manifest, document):
    document["samples"] = []
    assert validate_annotations(document, manifest)["valid"]
    assert not validate_annotations(document, manifest, require_ready=True)["valid"]


@pytest.mark.parametrize("field", ["question_scope", "answers"])
def test_null_core_collections_are_not_blank_templates(manifest, document, field):
    document["samples"][0][field] = None
    assert not validate_annotations(document, manifest)["valid"]


def test_duplicate_sample_and_question_targets_are_rejected(manifest, document):
    document["samples"].append(deepcopy(document["samples"][0]))
    assert "duplicate_sample_id" in codes(validate_annotations(document, manifest))
    document["samples"].pop()
    sample = document["samples"][0]
    sample["question_scope"].append(deepcopy(sample["question_scope"][0]))
    assert "duplicate_target" in codes(validate_annotations(document, manifest))


def test_duplicate_or_extra_answers_are_rejected(manifest, document):
    sample = document["samples"][0]
    sample["answers"].append(deepcopy(sample["answers"][0]))
    assert "duplicate_answer" in codes(validate_annotations(document, manifest))
    sample["answers"].pop()
    sample["answers"][0]["question_id"] = "Q404"
    assert "answer_outside_scope" in codes(validate_annotations(document, manifest))


def test_missing_declared_answer_warns_in_draft_and_blocks_ready(manifest, document):
    sample = document["samples"][0]
    sample["question_scope"].append({"question_id": "Q2", "sub_question_id": "Q2(1)"})
    assert validate_annotations(document, manifest)["valid"]
    assert "missing_answer" in codes(validate_annotations(document, manifest, require_ready=True))


@pytest.mark.parametrize("qid,sub", [("", None), (2, None), ("Q1", []), ("Q1", "")])
def test_target_identifiers_must_be_nonempty_strings(manifest, document, qid, sub):
    document["samples"][0]["question_scope"][0].update(question_id=qid, sub_question_id=sub)
    assert not validate_annotations(document, manifest)["valid"]


@pytest.mark.parametrize("bbox", [[-1, 0, 50, 20], [0, 0, 101, 80], [0, 0, 50, 81],
                                  [0, 0, 0, 20], [1, 0, 0, 20], [0, 0, 20, 0],
                                  [False, 0, 20, 20], [0.0, 0, 20, 20], [0, 0, 20], None])
def test_bbox_requires_positive_integer_in_bounds_storage_pixels(manifest, document, bbox):
    document["samples"][0]["answers"][0]["regions"][0]["bbox"] = bbox
    assert not validate_annotations(document, manifest)["valid"]


def test_region_asset_must_belong_to_current_sample_not_just_manifest(manifest, document):
    document["samples"][0]["answers"][0]["regions"][0]["asset_id"] = OTHER_ASSET
    assert "region_asset_outside_sample" in codes(validate_annotations(document, manifest))


@pytest.mark.parametrize("assets", [["asset_missing"], [ASSET, ASSET], [], None])
def test_sample_assets_must_exist_and_be_unique(manifest, document, assets):
    document["samples"][0]["asset_ids"] = assets
    assert not validate_annotations(document, manifest)["valid"]


@pytest.mark.parametrize("start,end", [(1, 3), (0, 2), (0, 100), (0, -1), (False, 3), (0, 3.0), (0, 0)])
def test_region_character_intervals_reject_gaps_overlaps_and_invalid_indices(manifest, document, start, end):
    document["samples"][0]["answers"][0]["regions"][0].update(start=start, end=end)
    assert not validate_annotations(document, manifest)["valid"]


def test_unicode_character_count_and_all_punctuation_are_covered(manifest, document):
    answer = document["samples"][0]["answers"][0]
    assert answer["regions"][-1]["end"] == len(answer["student_answer_text"])
    assert validate_annotations(document, manifest, require_ready=True)["valid"]
    answer["regions"][-1]["end"] += 1  # UTF-16 emoji counting would add a code unit.
    assert not validate_annotations(document, manifest)["valid"]


def test_punctuation_cannot_be_dropped_between_regions(manifest, document):
    answer = document["samples"][0]["answers"][0]
    answer["regions"][0].update(text="−4", end=2)
    # The following region still begins at 3: the comma is uncovered.
    assert "noncontiguous_character_ranges" in codes(validate_annotations(document, manifest))


def test_region_text_must_exactly_equal_source_slice_without_normalization(manifest, document):
    document["samples"][0]["answers"][0]["regions"][0]["text"] = "-4,"
    assert "region_text_mismatch" in codes(validate_annotations(document, manifest))


def test_region_order_is_not_automatically_sorted(manifest, document):
    document["samples"][0]["answers"][0]["regions"].reverse()
    assert not validate_annotations(document, manifest)["valid"]


def test_answered_requires_nonempty_text_and_regions(manifest, document):
    answer = document["samples"][0]["answers"][0]
    answer.update(student_answer_text="", regions=[])
    assert not validate_annotations(document, manifest)["valid"]


def test_blank_requires_visible_empty_answer_region(manifest, document):
    answer = document["samples"][0]["answers"][0]
    answer.update(status="blank", student_answer_text="", regions=[{"asset_id": ASSET, "bbox": [0, 0, 100, 80], "text": "", "start": 0, "end": 0}])
    assert validate_annotations(document, manifest, require_ready=True)["valid"]
    answer["regions"] = []
    assert not validate_annotations(document, manifest)["valid"]


def test_unseen_requires_empty_text_and_no_regions(manifest, document):
    answer = document["samples"][0]["answers"][0]
    answer.update(status="unseen", student_answer_text="", regions=[])
    assert validate_annotations(document, manifest, require_ready=True)["valid"]
    answer["regions"] = [{"asset_id": ASSET, "bbox": [0, 0, 100, 80], "text": "", "start": 0, "end": 0}]
    assert not validate_annotations(document, manifest)["valid"]


def test_unclear_requires_visible_region_and_explicit_unknown_marker(manifest, document):
    answer = document["samples"][0]["answers"][0]
    text = "−4[无法辨认]cm。"
    answer.update(status="unclear", student_answer_text=text, regions=[{"asset_id": ASSET, "bbox": [0, 0, 100, 80], "text": text, "start": 0, "end": len(text)}])
    assert validate_annotations(document, manifest, require_ready=True)["valid"]
    answer["student_answer_text"] = "模糊但擅自猜测为4"
    assert not validate_annotations(document, manifest)["valid"]


@pytest.mark.parametrize("status", ["unknown", "missing", "zero", None])
def test_unknown_status_is_not_coerced_to_blank_or_unseen(manifest, document, status):
    document["samples"][0]["answers"][0]["status"] = status
    assert not validate_annotations(document, manifest)["valid"]


@pytest.mark.parametrize("scope", ["page", "multi_page"])
def test_known_answer_crop_cannot_be_declared_full_page_or_multiple_pages(manifest, document, scope):
    document["samples"][0]["evaluation_scope"] = scope
    assert "crop_cannot_be_page" in codes(validate_annotations(document, manifest))


def test_mixed_asset_provenance_does_not_erase_crop_restriction(manifest, document):
    manifest["assets"][0]["source_kinds"].append("unclassified_image")
    document["samples"][0]["evaluation_scope"] = "page"
    assert "crop_cannot_be_page" in codes(validate_annotations(document, manifest))


def test_unclassified_page_role_is_a_human_declaration(manifest, document):
    manifest["assets"][0]["source_kinds"] = ["unclassified_image"]
    document["samples"][0]["evaluation_scope"] = "page"
    result = validate_annotations(document, manifest, require_ready=True)
    assert result["valid"], result["errors"]
    assert "human_page_role_confirmation" in {w["code"] for w in result["warnings"]}


def test_multi_page_requires_at_least_two_non_crop_assets(manifest, document):
    for asset in manifest["assets"]:
        asset["source_kinds"] = ["unclassified_image"]
    sample = document["samples"][0]
    sample["evaluation_scope"] = "multi_page"
    assert not validate_annotations(document, manifest)["valid"]
    sample["asset_ids"].append(OTHER_ASSET)
    assert validate_annotations(document, manifest, require_ready=True)["valid"]


@pytest.mark.parametrize("change", ["same_readers", "same_judge", "bad_a_hash", "bad_b_hash", "bad_decision"])
def test_filled_adjudication_claims_must_have_hashes_and_three_distinct_people(manifest, document, change):
    source = document["source_annotations"]
    if change == "same_readers": source["annotator_b"] = source["annotator_a"]
    elif change == "same_judge": document["annotator_id"] = source["annotator_a"]
    elif change == "bad_a_hash": source["a_sha256"] = "not-a-hash"
    elif change == "bad_b_hash": source["b_sha256"] = "0" * 63
    else: source["decision"] = "automatic"
    assert not validate_annotations(document, manifest)["valid"]


@pytest.mark.parametrize("field", ["annotator_id", "source_annotations"])
def test_missing_adjudication_metadata_blocks_ready_only(manifest, document, field):
    document[field] = None
    assert validate_annotations(document, manifest)["valid"]
    assert not validate_annotations(document, manifest, require_ready=True)["valid"]


@pytest.mark.parametrize("field,value", [("phase", "independent_b"), ("review_status", "pending"), ("privacy_status", "pending_review"), ("split", "unassigned")])
def test_ready_requires_adjudicated_approved_and_assigned(manifest, document, field, value):
    if field == "phase": document[field] = value
    else: document["samples"][0][field] = value
    assert validate_annotations(document, manifest)["valid"]
    assert not validate_annotations(document, manifest, require_ready=True)["valid"]


@pytest.mark.parametrize("field", ["source_role_confirmed", "grouping_confirmed"])
def test_ready_requires_explicit_human_role_and_grouping_confirmation(manifest, document, field):
    sample = document["samples"][0]
    sample[field] = False
    assert validate_annotations(document, manifest)["valid"]
    assert not validate_annotations(document, manifest, require_ready=True)["valid"]
    sample.pop(field)
    assert validate_annotations(document, manifest)["valid"]
    assert not validate_annotations(document, manifest, require_ready=True)["valid"]


@pytest.mark.parametrize("field", ["source_role_confirmed", "grouping_confirmed"])
@pytest.mark.parametrize("value", [None, "true", 1])
def test_human_confirmation_values_must_be_booleans_when_present(manifest, document, field, value):
    document["samples"][0][field] = value
    assert not validate_annotations(document, manifest)["valid"]


@pytest.mark.parametrize("value", [None, [], "annotation", 3])
def test_malformed_document_returns_structured_errors_without_exceptions(manifest, value):
    result = validate_annotations(value, manifest)
    assert not result["valid"]
    assert all(set(error) == {"path", "code"} for error in result["errors"])


@pytest.mark.parametrize("field,value", [("width", 0), ("height", True), ("sha256", "x" * 64), ("asset_id", "asset_wrong")])
def test_manifest_geometry_and_content_identity_must_be_valid(manifest, document, field, value):
    manifest["assets"][0][field] = value
    assert not validate_annotations(document, manifest)["valid"]


def test_validation_does_not_mutate_or_read_source_files(manifest, document):
    before = deepcopy((document, manifest))
    result = validate_annotations(document, manifest, require_ready=True)
    assert result["valid"]
    assert (document, manifest) == before
