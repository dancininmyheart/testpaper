"""Local-only candidate inventory and independent human-annotation workflow."""
from __future__ import annotations

import argparse
from copy import deepcopy
import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path


VERSION = "answer_dataset_v1"
ROOT = Path(__file__).resolve().parents[2]


def load(path):
    def invalid(value):
        raise ValueError("nonfinite_json")
    return json.loads(Path(path).read_text(encoding="utf-8"), parse_constant=invalid)


def write(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)+"\n", encoding="utf-8")


def new_directory(path):
    path = Path(path)
    if path.exists() and any(path.iterdir()):
        raise ValueError("output_must_be_new_or_empty")
    path.mkdir(parents=True, exist_ok=True)
    return path


def sha(path):
    result = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024*1024), b""):
            result.update(block)
    return result.hexdigest()


def make_templates(assets):
    samples = [{"sample_id": None, "student_group": None, "template_group": None,
                "split": "unassigned", "evaluation_scope": "crop", "asset_ids": [asset["asset_id"]],
                "privacy_status": "pending_review", "source_role_confirmed": False,
                "grouping_confirmed": False, "review_status": "pending", "question_scope": [],
                "answers": [], "notes": ""} for asset in assets]
    return [{"schema_version": VERSION, "synthetic": False, "phase": phase, "annotator_id": None,
             "source_annotations": None, "samples": deepcopy(samples)}
            for phase in ("independent_a", "independent_b", "adjudicated")]


def target(answer):
    return answer.get("question_id"), answer.get("sub_question_id") or None


def sample_domain(sample):
    return {"asset_ids": sample["asset_ids"],
            "question_scope": sorted([list(target(q)) for q in sample["question_scope"]],
                                     key=lambda q: (str(q[0]), str(q[1])))}


def payload(sample):
    return {"student_group": sample["student_group"], "template_group": sample["template_group"],
            "evaluation_scope": sample["evaluation_scope"], **sample_domain(sample),
            "answers": sorted([{k: answer.get(k) for k in (
                "question_id", "sub_question_id", "status", "student_answer_text", "regions")}
                               for answer in sample["answers"]], key=lambda q: tuple(map(str, target(q))))}


def independent_complete(document):
    """Completeness supplement; detailed validity remains the validator's job."""
    if not isinstance(document, dict) or not isinstance(document.get("annotator_id"), str):
        return False
    if not document["annotator_id"].strip() or not isinstance(document.get("samples"), list) or not document["samples"]:
        return False
    for sample in document["samples"]:
        if not isinstance(sample, dict) or any(not isinstance(sample.get(k), str) or not sample[k].strip()
                for k in ("sample_id", "student_group", "template_group")):
            return False
        scope, answers = sample.get("question_scope"), sample.get("answers")
        if not isinstance(scope, list) or not scope or not isinstance(answers, list):
            return False
        if not all(isinstance(row, dict) for row in scope+answers):
            return False
        try:
            scope_keys, answer_keys = [target(q) for q in scope], [target(q) for q in answers]
            if len(set(scope_keys)) != len(scope_keys) or set(scope_keys) != set(answer_keys) or len(answers) != len(scope):
                return False
        except TypeError:
            return False
        if any(not isinstance(a.get("status"), str) or a["status"] not in {"answered", "blank", "unseen", "unclear"}
               or not isinstance(a.get("student_answer_text"), str) or not isinstance(a.get("regions"), list)
               for a in answers):
            return False
    return True


def compare_documents(a, b, manifest):
    from .annotations import validate_annotations
    if not isinstance(a, dict) or not isinstance(b, dict):
        return {"valid": False, "errors": [{"path": "$", "code": "invalid_independent_document"}],
                "disagreement_samples": None, "differences": []}
    errors = []
    for name, document, phase in (("a", a, "independent_a"), ("b", b, "independent_b")):
        checked = validate_annotations(document, manifest)
        if not checked["valid"]:
            errors.append({"path": name, "code": "invalid_independent_annotation"})
            continue
        if document.get("phase") != phase or not independent_complete(document):
            errors.append({"path": name, "code": "incomplete_independent_annotation"})
    if a.get("annotator_id") == b.get("annotator_id"):
        errors.append({"path": "annotator_id", "code": "independent_people_must_differ"})
    if a.get("synthetic") != b.get("synthetic"):
        errors.append({"path": "synthetic", "code": "synthetic_flags_differ"})
    if errors:
        return {"valid": False, "errors": errors, "disagreement_samples": None, "differences": []}
    left, right = [{s["sample_id"]: s for s in d["samples"]} for d in (a, b)]
    if set(left) != set(right) or any(sample_domain(left[k]) != sample_domain(right[k]) for k in left):
        return {"valid": False, "errors": [{"path": "samples", "code": "annotation_domains_differ"}],
                "disagreement_samples": None, "differences": []}
    differences = []
    for sample_id in sorted(left):
        first, second = payload(left[sample_id]), payload(right[sample_id])
        fields = [field for field in first if first[field] != second[field]]
        if fields:
            differences.append({"sample_id": sample_id, "fields": fields})
    return {"valid": True, "errors": [], "sample_count": len(left),
            "disagreement_samples": len(differences), "differences": differences,
            "interpretation": "agreement only; no automatic choice of correct label"}


def inventory_bundle(sources, output, *, selection_size=20, seed=1729, synthetic=False):
    from .inventory import scan_sources
    if selection_size < 1:
        raise ValueError("selection_size_must_be_positive")
    for source in sources:
        if output.resolve().is_relative_to(Path(source["root"]).resolve()):
            raise ValueError("output_must_not_be_inside_source")
    output = new_directory(output)
    manifest, private_index = scan_sources(sources)
    manifest["synthetic"] = bool(synthetic)
    private_index["synthetic"] = bool(synthetic)
    ordered = sorted(manifest["assets"], key=lambda a: (
        "answer_crop" not in a["source_kinds"],
        hashlib.sha256(f"{seed}|{a['asset_id']}".encode()).hexdigest()))
    selected = ordered[:selection_size]
    write(output/"manifest.json", manifest)
    write(output/"private_index.json", private_index)
    write(output/"selected_assets.json", {"seed": seed, "synthetic": bool(synthetic),
          "purpose": "synthetic_workflow_fixture" if synthetic else "annotation_workflow_pilot_not_test_set",
          "asset_ids": [a["asset_id"] for a in selected]})
    for name, document in zip(("annotation_a.json", "annotation_b.json", "adjudicated.json"), make_templates(selected)):
        document["synthetic"] = bool(synthetic)
        write(output/name, document)
    with (output/"worklist.csv").open("w", encoding="utf-8", newline="") as stream:
        fields = ["asset_id", "synthetic", "width", "height", "source_kinds", "sample_id", "student_group", "template_group",
                  "evaluation_scope", "privacy_status", "source_role_confirmed", "grouping_confirmed", "notes"]
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for asset in selected:
            writer.writerow({"asset_id": asset["asset_id"], "synthetic": str(bool(synthetic)).lower(),
                "width": asset["width"], "height": asset["height"],
                "source_kinds": "|".join(asset["source_kinds"]), "evaluation_scope": "crop",
                "privacy_status": "pending_review", "source_role_confirmed": "false", "grouping_confirmed": "false"})
    from .annotations import validate_annotations
    draft = validate_annotations(load(output/"annotation_a.json"), manifest)
    ready = validate_annotations(load(output/"adjudicated.json"), manifest, require_ready=True)
    write(output/"draft_validation.json", draft)
    write(output/"ready_validation.json", ready)
    report = {"schema_version": VERSION, "generated_at": datetime.now(timezone.utc).isoformat(),
              "status": "SYNTHETIC_ANNOTATION_WORKFLOW_FIXTURE" if synthetic else "AWAITING_INDEPENDENT_HUMAN_ANNOTATION",
              "synthetic": bool(synthetic),
              "summary": manifest["summary"], "selected_image_assets": len(selected),
              "confirmed_answer_sheets": 0, "independently_annotated_samples": 0,
              "evaluation_ready": False, "draft_shape_valid": draft["valid"], "ready_validation_passed": ready["valid"],
              "external_model_calls": 0,
              "source_sha256": {p.name: sha(p) for p in Path(__file__).parent.glob("*.py")},
              "inventory_sha256": sha(output/"manifest.json"), "selection_seed": seed,
              "limitations": ["image assets are not counted as answer sheets", "SHA256 is byte-level deduplication only",
                              "actual student/template and same-origin grouping require human review",
                              "no human truth has been generated by this command"]}
    write(output/"preparation_report.json", report)
    (output/"START_HERE.md").write_text(
        "# 人工标注工作包\n\n" +
        ("状态：合成图片演示，不得计入真实研究数据。\n\n" if synthetic else
         "状态：等待独立人工标注，尚无可用真实测试真值。\n\n") +
        "1. 先读项目中的experiments/answer_dataset/ANNOTATION_GUIDE.md。\n"
        "2. private_index.json仅供本地定位原图，包含原路径，不能直接分享或提交Git；图像也未自动脱敏。\n"
        "3. worklist.csv是协调工作单，不能替代JSON标注；填伪名分组、确认素材角色、人工脱敏及同源关系。\n"
        "4. annotation_a.json与annotation_b.json交给两位人员分别标注，不互看答案、不看AI结果。\n"
        "5. 裁决者完成adjudicated.json，保留原文和区域；随后compare、split、freeze。\n\n"
        "预选的是图片资产，不保证为独立答卷或完整页面；已知裁剪图只允许crop范围。\n"
        "原始像素坐标不自动旋转；若需旋转/遮挡，另存派生图后重新建清单。\n",
        encoding="utf-8")
    return report


def verify_assets(document, manifest, private_index):
    """Resolve only declared local roots and recheck the reviewed image content."""
    from PIL import Image
    from .inventory import _is_link, _metadata
    errors = []
    assets = {a["asset_id"]: a for a in manifest["assets"]}
    used = {a for s in document.get("samples", []) for a in s.get("asset_ids", [])}
    if not isinstance(private_index, dict) or private_index.get("local_only") is not True:
        return [{"path": "private_index", "code": "local_only_index_required"}]
    roots, locations_by_asset = private_index.get("roots"), private_index.get("assets")
    if (private_index.get("schema_version") != VERSION or not isinstance(roots, dict)
            or not isinstance(locations_by_asset, dict)):
        return [{"path": "private_index", "code": "invalid_private_index_shape"}]
    if any(not isinstance(v, str) or not Path(v).is_absolute() for v in roots.values()):
        return [{"path": "private_index.roots", "code": "absolute_source_roots_required"}]
    for asset_id in sorted(used):
        valid_alias = False
        locations = locations_by_asset.get(asset_id, [])
        if not isinstance(locations, list) or any(not isinstance(item, dict) for item in locations):
            errors.append({"path": "private_index.assets."+asset_id, "code": "invalid_source_locations"})
            continue
        for location in locations:
            source_id = location.get("source_id")
            if not isinstance(source_id, str):
                continue
            root_value = roots.get(source_id)
            relative = location.get("relative_path")
            if not isinstance(root_value, str) or not isinstance(relative, str):
                continue
            try:
                root, rel = Path(root_value), Path(relative)
                if rel.is_absolute() or ".." in rel.parts:
                    continue
                candidate = root / rel
                if any(_is_link(p) for p in (candidate, *candidate.parents)):
                    continue
                candidate = candidate.resolve()
                if not candidate.is_relative_to(root.resolve()) or not candidate.is_file():
                    continue
                # Same single-open hash/header/fstat checks as inventory; no second parse of another file version.
                metadata = _metadata(candidate)
                if any(metadata[field] != assets[asset_id][field] for field in (
                        "asset_id", "sha256", "width", "height", "byte_size", "media_type")):
                    continue
                valid_alias = True
                break
            except (OSError, ValueError, KeyError, RuntimeError, SyntaxError, EOFError,
                    Image.DecompressionBombWarning, Image.DecompressionBombError):
                continue
        if not valid_alias:
            errors.append({"path": f"assets.{asset_id}", "code": "source_image_missing_changed_or_outside_root"})
    return errors


def freeze_bundle(manifest_path, a_path, b_path, final_path, private_path, output, *, allow_synthetic_demo=False):
    from .annotations import validate_annotations
    from .splits import split_leaks
    output = new_directory(output)
    def reject_input(code):
        result = {"schema_version": VERSION, "frozen": False, "dataset_kind": "unknown_unready",
                  "errors": [{"path": "inputs", "code": code}], "external_model_calls": 0}
        write(output/"freeze_report.json", result)
        return result
    try:
        manifest, a, b, final, private_index = map(load, (manifest_path, a_path, b_path, final_path, private_path))
    except (OSError, ValueError, TypeError):
        return reject_input("unreadable_or_invalid_json_input")
    if not all(isinstance(d, dict) for d in (manifest, a, b, final, private_index)):
        return reject_input("invalid_document_object")
    checked = validate_annotations(final, manifest, require_ready=True)
    errors = [{"path": "adjudicated."+e["path"], "code": e["code"]} for e in checked["errors"]]
    comparison = compare_documents(a, b, manifest)
    errors.extend(comparison["errors"])
    synthetic = final.get("synthetic")
    if synthetic is True and not allow_synthetic_demo:
        errors.append({"path": "synthetic", "code": "synthetic_data_cannot_be_frozen_as_real"})
    if a.get("synthetic") != synthetic or b.get("synthetic") != synthetic:
        errors.append({"path": "synthetic", "code": "synthetic_flags_differ"})
    source = final.get("source_annotations") or {}
    if not isinstance(source, dict):
        source = {}
    for field, expected in (("a_sha256", sha(a_path)), ("b_sha256", sha(b_path)),
                            ("annotator_a", a.get("annotator_id")), ("annotator_b", b.get("annotator_id"))):
        if source.get(field) != expected:
            errors.append({"path": "source_annotations."+field, "code": "independent_source_mismatch"})
    if checked["valid"] and comparison["valid"]:
        left = {s["sample_id"]: s for s in a["samples"]}
        right = {s["sample_id"]: s for s in b["samples"]}
        final_samples = {s["sample_id"]: s for s in final["samples"]}
        if set(left) != set(final_samples) or any(sample_domain(left[k]) != sample_domain(final_samples[k]) for k in left):
            errors.append({"path": "samples", "code": "adjudicated_domain_differs"})
        else:
            for sample_id, sample in final_samples.items():
                differs = payload(left[sample_id]) != payload(right[sample_id]) or payload(left[sample_id]) != payload(sample)
                if source.get("decision") == "agreed" and differs:
                    errors.append({"path": f"samples.{sample_id}", "code": "agreed_labels_differ"})
                if source.get("decision") == "resolved" and differs and not str(sample.get("notes") or "").strip():
                    errors.append({"path": f"samples.{sample_id}.notes", "code": "resolution_rationale_required"})
        leaks = split_leaks(final["samples"], manifest)
        if leaks:
            errors.append({"path": "split", "code": "student_template_or_content_leakage"})
        if {s["split"] for s in final["samples"]} != {"dev", "test"}:
            errors.append({"path": "split", "code": "both_dev_and_test_required"})
        errors.extend(verify_assets(final, manifest, private_index))
    report = {"schema_version": VERSION, "frozen": not errors,
              "dataset_kind": "synthetic_demo" if synthetic else ("real_candidate_unready" if errors else "real_human_annotated"),
              "errors": errors, "independent_comparison": comparison,
              "annotation_files_sha256": {"a": sha(a_path), "b": sha(b_path), "adjudicated": sha(final_path)},
              "inventory_sha256": sha(manifest_path), "external_model_calls": 0,
              "verification_limit": "structural checks and source hashes do not prove actual human independence or visual truth"}
    write(output/"freeze_report.json", report)
    if not errors:
        write(output/"gold.json", final)
        used = {asset_id for sample in final["samples"] for asset_id in sample["asset_ids"]}
        write(output/"manifest.json", {"schema_version": VERSION,
              "assets": [asset for asset in manifest["assets"] if asset["asset_id"] in used]})
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    inventory = sub.add_parser("inventory", help="create local metadata inventory and blank human work packet")
    inventory.add_argument("--crop-root", type=Path, default=ROOT/"outputs/answer_sheet_crops")
    inventory.add_argument("--storage-root", type=Path, default=ROOT/"outputs/platform/storage")
    inventory.add_argument("--selection-size", type=int, default=20)
    inventory.add_argument("--seed", type=int, default=1729)
    inventory.add_argument("--output", type=Path, required=True)
    validate = sub.add_parser("validate", help="validate draft or adjudicated readiness")
    validate.add_argument("--annotations", type=Path, required=True)
    validate.add_argument("--manifest", type=Path, required=True)
    validate.add_argument("--ready", action="store_true")
    validate.add_argument("--report", type=Path)
    compare = sub.add_parser("compare", help="compare complete independent labels without picking gold")
    for name in ("a", "b", "manifest"):
        compare.add_argument("--"+name, type=Path, required=True)
    compare.add_argument("--report", type=Path)
    split = sub.add_parser("split", help="assign transitive student/template/content groups")
    split.add_argument("--annotations", type=Path, required=True)
    split.add_argument("--manifest", type=Path, required=True)
    split.add_argument("--output", type=Path, required=True)
    freeze = sub.add_parser("freeze", help="freeze verified local images and completed adjudicated labels")
    for name in ("a", "b", "adjudicated", "manifest", "private-index", "output"):
        freeze.add_argument("--"+name, type=Path, required=True)
    freeze.add_argument("--allow-synthetic-demo", action="store_true")
    demo = sub.add_parser("demo", help="run the local workflow on explicitly synthetic material")
    demo.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == "inventory":
            report = inventory_bundle([
                {"source_id": "answer_crops", "root": args.crop_root, "source_kind": "answer_crop"},
                {"source_id": "stored_images", "root": args.storage_root, "source_kind": "unclassified_image"},
            ], args.output, selection_size=args.selection_size, seed=args.seed)
            success = report["draft_shape_valid"] and not report["ready_validation_passed"]
            print(json.dumps({"status": report["status"], "summary": report["summary"],
                              "selected_image_assets": report["selected_image_assets"], "evaluation_ready": False}))
        elif args.command == "validate":
            from .annotations import validate_annotations
            report = validate_annotations(load(args.annotations), load(args.manifest), require_ready=args.ready)
            if args.report:
                write(args.report, report)
            success = report["valid"]
            print(json.dumps({"valid": success, "errors": len(report["errors"]), "warnings": len(report["warnings"])}))
        elif args.command == "compare":
            a, b = load(args.a), load(args.b)
            report = compare_documents(a, b, load(args.manifest))
            if report["valid"]:
                report["source_annotations"] = {"a_sha256": sha(args.a), "b_sha256": sha(args.b),
                    "annotator_a": a["annotator_id"], "annotator_b": b["annotator_id"], "decision": None}
            if args.report:
                write(args.report, report)
            success = report["valid"]
            print(json.dumps({"valid": success, "disagreement_samples": report["disagreement_samples"]}))
        elif args.command == "split":
            from .annotations import validate_annotations
            from .splits import assign_splits
            document, manifest = load(args.annotations), load(args.manifest)
            if not validate_annotations(document, manifest)["valid"]:
                raise ValueError("invalid_annotation_document")
            document["samples"] = assign_splits(document["samples"], manifest)
            output = new_directory(args.output)
            write(output/"annotations_split.json", document)
            print(json.dumps({"split_counts": {s: sum(row["split"] == s for row in document["samples"]) for s in ("dev", "test")}}))
            success = True
        elif args.command == "freeze":
            report = freeze_bundle(args.manifest, args.a, args.b, args.adjudicated, args.private_index,
                                   args.output, allow_synthetic_demo=args.allow_synthetic_demo)
            success = report["frozen"]
            print(json.dumps({"frozen": success, "dataset_kind": report["dataset_kind"], "errors": len(report["errors"])}))
        else:
            from .demo import run_demo
            report = run_demo(args.output)
            success = report["all_checks_passed"]
            print(json.dumps(report))
        return 0 if success else 2
    except (OSError, ValueError, TypeError, KeyError) as exc:
        # Local paths can contain student identifiers; never echo exception text.
        print(json.dumps({"error": type(exc).__name__, "status": "failed"}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
