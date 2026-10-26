from copy import deepcopy
import json

import pytest

from experiments.answer_dataset.prepare import (make_templates, compare_documents, independent_complete,
                                                freeze_bundle, load, write, sha, verify_assets)


def manifest():
    return {"schema_version": "answer_dataset_v1", "assets": [{
        "asset_id": "asset_"+"a"*64, "sha256": "a"*64, "width": 40, "height": 20,
        "byte_size": 100, "media_type": "image/png", "source_kinds": ["answer_crop"],
        "source_ids": ["synthetic"]}]}


def completed(phase="independent_a", annotator="reviewer_a"):
    doc = make_templates(manifest()["assets"])[0]
    doc.update(phase=phase, annotator_id=annotator, synthetic=True)
    sample = doc["samples"][0]
    sample.update(sample_id="s1", student_group="stu1", template_group="tpl1",
                  privacy_status="approved", source_role_confirmed=True, grouping_confirmed=True,
                  question_scope=[{"question_id": "Q1", "sub_question_id": None}],
                  answers=[{"question_id": "Q1", "sub_question_id": None, "status": "answered",
                            "student_answer_text": "-4，", "regions": [{
                                "asset_id": "asset_"+"a"*64, "bbox": [0, 0, 20, 10],
                                "text": "-4，", "start": 0, "end": 3}], "notes": ""}])
    return doc


def test_templates_never_invent_truth_or_human_review():
    a, b, final = make_templates(manifest()["assets"])
    assert [d["phase"] for d in (a, b, final)] == ["independent_a", "independent_b", "adjudicated"]
    assert all(d["annotator_id"] is None and not d["synthetic"] for d in (a, b, final))
    for doc in (a, b, final):
        s = doc["samples"][0]
        assert s["sample_id"] is None and not s["grouping_confirmed"]
        assert s["question_scope"] == [] and s["answers"] == []
        assert s["split"] == "unassigned" and s["privacy_status"] == "pending_review"
    a["samples"][0]["answers"].append({"student_answer_text": "only in A"})
    assert not b["samples"][0]["answers"] and not final["samples"][0]["answers"]


def test_empty_independent_documents_are_not_complete_even_if_draft_shape_valid():
    assert not independent_complete(make_templates(manifest()["assets"])[0])
    assert independent_complete(completed())


def test_compare_reports_punctuation_disagreement_without_selecting_gold():
    a, b = completed(), completed("independent_b", "reviewer_b")
    b["samples"][0]["answers"][0].update(student_answer_text="-4")
    b["samples"][0]["answers"][0]["regions"][0].update(text="-4", end=2)
    comparison = compare_documents(a, b, manifest())
    assert comparison["valid"]
    assert comparison["disagreement_samples"] == 1
    assert comparison["differences"][0]["sample_id"] == "s1"
    assert "gold" not in comparison


def test_compare_refuses_empty_or_same_person_independent_labels():
    a, b = make_templates(manifest()["assets"])[:2]
    assert not compare_documents(a, b, manifest())["valid"]


@pytest.fixture(scope="module")
def workflow(tmp_path_factory):
    from experiments.answer_dataset.demo import run_demo
    root = tmp_path_factory.mktemp("synthetic_workflow")
    report = run_demo(root)
    return root, report


def test_synthetic_workflow_exercises_success_and_rejection_paths(workflow):
    root, report = workflow
    assert report["all_checks_passed"]
    assert report["external_model_calls"] == 0 and report["actual_human_annotations"] == 0
    assert load(root/"frozen_synthetic/gold.json")["synthetic"] is True
    assert not (root/"rejected_as_real/gold.json").exists()
    assert not (root/"rejected_changed_source/gold.json").exists()


def test_empty_a_b_cannot_be_used_to_freeze_a_completed_adjudication(workflow, tmp_path):
    root, _ = workflow
    current_manifest = load(root/"packet/manifest.json")
    a, b, _ = make_templates(current_manifest["assets"])
    for doc, person in ((a, "demo_reader_a"), (b, "demo_reader_b")):
        doc.update(synthetic=True, annotator_id=person)
    a_path, b_path, final_path = [tmp_path/name for name in ("a.json", "b.json", "final.json")]
    write(a_path, a)
    write(b_path, b)
    final = load(root/"demo_adjudicated.json")
    final["source_annotations"].update(a_sha256=sha(a_path), b_sha256=sha(b_path))
    write(final_path, final)
    result = freeze_bundle(root/"packet/manifest.json", a_path, b_path, final_path,
                           root/"packet/private_index.json", tmp_path/"blocked", allow_synthetic_demo=True)
    assert not result["frozen"]
    assert any(e["code"] == "incomplete_independent_annotation" for e in result["errors"])
    assert not (tmp_path/"blocked/gold.json").exists()


def test_agreed_declaration_cannot_hide_actual_independent_disagreement(workflow, tmp_path):
    root, _ = workflow
    final = load(root/"demo_adjudicated.json")
    final["source_annotations"]["decision"] = "agreed"
    final_path = tmp_path/"false_agreement.json"
    write(final_path, final)
    report = freeze_bundle(root/"packet/manifest.json", root/"demo_a.json", root/"demo_b.json", final_path,
                           root/"packet/private_index.json", tmp_path/"blocked", allow_synthetic_demo=True)
    assert not report["frozen"]
    assert any(e["code"] == "agreed_labels_differ" for e in report["errors"])


def test_resolution_requires_rationale_for_the_disagreeing_sample(workflow, tmp_path):
    root, _ = workflow
    final = load(root/"demo_adjudicated.json")
    final["samples"][0]["notes"] = ""
    final_path = tmp_path/"no_rationale.json"
    write(final_path, final)
    report = freeze_bundle(root/"packet/manifest.json", root/"demo_a.json", root/"demo_b.json", final_path,
                           root/"packet/private_index.json", tmp_path/"blocked", allow_synthetic_demo=True)
    assert not report["frozen"]
    assert any(e["code"] == "resolution_rationale_required" for e in report["errors"])


def test_private_index_cannot_escape_its_declared_roots(workflow):
    root, _ = workflow
    index = load(root/"packet/private_index.json")
    for locations in index["assets"].values():
        for item in locations:
            item["relative_path"] = "../outside.png"
    errors = verify_assets(load(root/"demo_adjudicated.json"), load(root/"packet/manifest.json"), index)
    assert len(errors) == 3


def test_invalid_independent_status_is_reported_without_completeness_crash():
    a, b = completed(), completed("independent_b", "reviewer_b")
    a["samples"][0]["answers"][0]["status"] = []
    assert not compare_documents(a, b, manifest())["valid"]


@pytest.mark.parametrize("malformed", [{"assets": []}, {"roots": []}, {"location": None}])
def test_malformed_private_location_index_fails_closed(workflow, malformed):
    root, _ = workflow
    index = load(root/"packet/private_index.json")
    if "location" in malformed:
        index["assets"][next(iter(index["assets"]))] = [None]
    else:
        index.update(malformed)
    result = verify_assets(load(root/"demo_adjudicated.json"), load(root/"packet/manifest.json"), index)
    assert result and all("code" in e for e in result)


def test_nonobject_freeze_input_saves_rejection_report(workflow, tmp_path):
    root, _ = workflow
    bad = tmp_path/"bad.json"
    write(bad, [])
    result = freeze_bundle(root/"packet/manifest.json", bad, root/"demo_b.json", root/"demo_adjudicated.json",
                           root/"packet/private_index.json", tmp_path/"blocked", allow_synthetic_demo=True)
    assert not result["frozen"]
    assert (tmp_path/"blocked/freeze_report.json").exists()
    assert not (tmp_path/"blocked/gold.json").exists()


def test_demo_packet_templates_are_all_explicitly_synthetic(workflow):
    root, _ = workflow
    for name in ("annotation_a.json", "annotation_b.json", "adjudicated.json", "preparation_report.json"):
        assert load(root/"packet"/name)["synthetic"] is True


@pytest.mark.parametrize("exception_name", ["DecompressionBombWarning", "DecompressionBombError"])
def test_large_image_header_rejection_is_saved_as_source_failure(workflow, monkeypatch, exception_name):
    from PIL import Image
    from experiments.answer_dataset import inventory
    root, _ = workflow

    def rejected_header(path):
        raise getattr(Image, exception_name)("synthetic oversized header")

    monkeypatch.setattr(inventory, "_metadata", rejected_header)
    result = verify_assets(load(root/"demo_adjudicated.json"), load(root/"packet/manifest.json"),
                           load(root/"packet/private_index.json"))
    assert len(result) == 3
    assert all(e["code"] == "source_image_missing_changed_or_outside_root" for e in result)
    a, b = completed(), completed("independent_b", "reviewer_a")
    assert not compare_documents(a, b, manifest())["valid"]
