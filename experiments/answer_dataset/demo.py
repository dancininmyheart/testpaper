"""Explicitly synthetic workflow fixture, separate from actual image candidates."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path

from .prepare import (VERSION, compare_documents, freeze_bundle, inventory_bundle,
                      load, new_directory, sha, write)


def run_demo(output):
    from PIL import Image, ImageDraw
    from .annotations import validate_annotations
    from .splits import assign_splits
    output = new_directory(output)
    source = output/"synthetic_images"
    source.mkdir()
    paths = []
    for index, text in enumerate(("Q1: -4 cm.", "Q1: 3x=9, x=3.", "Q1: ?????????")):
        path = source/f"synthetic_{index}.png"
        picture = Image.new("RGB", (360, 150), "white")
        drawing = ImageDraw.Draw(picture)
        drawing.text((10, 10), text, fill="black")
        drawing.text((10, 130), f"SYNTHETIC WORKFLOW FIXTURE {index}", fill="gray")
        picture.save(path)
        paths.append(path)
    packet = output/"packet"
    inventory_bundle([{"source_id": "synthetic_fixture", "root": source, "source_kind": "answer_crop"}], packet, synthetic=True)
    manifest = load(packet/"manifest.json")
    base = load(packet/"annotation_a.json")
    base["synthetic"] = True
    base["annotator_id"] = "demo_reader_a"
    samples = []
    texts = ("-4 cm.", "3x=9, x=3.", "[无法辨认]")
    for index, (path, text) in enumerate(zip(paths, texts)):
        sample = deepcopy(base["samples"][0])
        asset_id = "asset_"+sha(path)
        sample.update(sample_id=f"demo_sample_{index}", student_group=f"demo_student_{index}",
                      template_group=f"demo_template_{index}", asset_ids=[asset_id],
                      privacy_status="approved", source_role_confirmed=True, grouping_confirmed=True,
                      question_scope=[{"question_id": "Q1", "sub_question_id": None}],
                      answers=[{"question_id": "Q1", "sub_question_id": None,
                                "status": "unclear" if index == 2 else "answered", "student_answer_text": text,
                                "regions": [{"asset_id": asset_id, "bbox": [5, 5, 280, 45],
                                             "text": text, "start": 0, "end": len(text)}], "notes": "synthetic fixture"}],
                      notes="合成工作流声明，未进行真实独立人工标注。")
        if index == 0:
            sample["question_scope"] += [{"question_id": q, "sub_question_id": None} for q in ("Q2", "Q3")]
            sample["answers"] += [
                {"question_id": "Q2", "sub_question_id": None, "status": "blank", "student_answer_text": "",
                 "regions": [{"asset_id": asset_id, "bbox": [5, 50, 280, 100], "text": "", "start": 0, "end": 0}]},
                {"question_id": "Q3", "sub_question_id": None, "status": "unseen", "student_answer_text": "", "regions": []},
            ]
        samples.append(sample)
    base["samples"] = samples
    second = deepcopy(base)
    second.update(phase="independent_b", annotator_id="demo_reader_b")
    # Deliberately different mock labels exercise adjudication, not model accuracy.
    second["samples"][0]["answers"][0]["student_answer_text"] = "4 cm."
    second["samples"][0]["answers"][0]["regions"][0].update(text="4 cm.", end=len("4 cm."))
    a_path, b_path, final_path = [output/name for name in ("demo_a.json", "demo_b.json", "demo_adjudicated.json")]
    write(a_path, base)
    write(b_path, second)
    comparison = compare_documents(base, second, manifest)
    write(output/"comparison.json", comparison)
    final = deepcopy(base)
    final.update(phase="adjudicated", annotator_id="demo_judge", source_annotations={
        "a_sha256": sha(a_path), "b_sha256": sha(b_path), "annotator_a": "demo_reader_a",
        "annotator_b": "demo_reader_b", "decision": "resolved"})
    for sample in final["samples"]:
        sample["review_status"] = "adjudicated"
    final["samples"][0]["notes"] = "合成裁决演示：模拟核对原图后保留负号；不代表真实人工裁决。"
    final["samples"] = assign_splits(final["samples"], manifest)
    write(final_path, final)
    real_rejection = freeze_bundle(packet/"manifest.json", a_path, b_path, final_path, packet/"private_index.json",
                                   output/"rejected_as_real")
    frozen = freeze_bundle(packet/"manifest.json", a_path, b_path, final_path, packet/"private_index.json",
                           output/"frozen_synthetic", allow_synthetic_demo=True)
    broken = deepcopy(final)
    region = broken["samples"][0]["answers"][0]["regions"][0]
    region.update(text=region["text"][:-1], end=region["end"]-1)
    missing_character = validate_annotations(broken, manifest, require_ready=True)
    write(output/"rejected_incomplete_characters.json", missing_character)
    original_bytes = paths[0].read_bytes()
    try:
        paths[0].write_bytes(original_bytes+b"synthetic-source-change")
        changed = freeze_bundle(packet/"manifest.json", a_path, b_path, final_path, packet/"private_index.json",
                                output/"rejected_changed_source", allow_synthetic_demo=True)
    finally:
        paths[0].write_bytes(original_bytes)
    checks = {
        "independent_disagreement_detected": comparison["valid"] and comparison["disagreement_samples"] == 1,
        "synthetic_cannot_freeze_as_real": not real_rejection["frozen"],
        "explicit_synthetic_demo_can_freeze": frozen["frozen"] and frozen["dataset_kind"] == "synthetic_demo",
        "omitted_character_coverage_rejected": not missing_character["valid"],
        "changed_image_hash_rejected": not changed["frozen"] and any(
            e["code"] == "source_image_missing_changed_or_outside_root" for e in changed["errors"]),
        "both_dev_and_test_present": {s["split"] for s in final["samples"]} == {"dev", "test"},
    }
    report = {"schema_version": VERSION, "synthetic": True, "status": "SYNTHETIC_WORKFLOW_SMOKE_TEST",
              "all_checks_passed": all(checks.values()), "checks": checks, "sample_count": len(samples),
              "external_model_calls": 0, "actual_human_annotations": 0,
              "limitation": "programmatic fixture labels and role IDs test tools, not real answer-sheet accuracy"}
    write(output/"workflow_report.json", report)
    return report
