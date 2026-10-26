"""Validate manual annotation structure without reading images or source files.

Human identities, independent work, privacy, page roles and the visible contents
of boxes are declarations here. Source-file hashes and actual image content must
be checked by the preparation CLI and the people conducting adjudication.
"""

from __future__ import annotations

from collections.abc import Mapping
import re
from typing import Any


SCHEMA_VERSION = "answer_dataset_v1"
_HASH = re.compile(r"[0-9a-fA-F]{64}\Z")
_STATUSES = {"answered", "blank", "unseen", "unclear"}


def _nonempty_string(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _integer(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


class _Validation:
    def __init__(self, require_ready: bool):
        self.require_ready = require_ready
        self.errors: list[dict] = []
        self.warnings: list[dict] = []
        self.summary = {
            "synthetic": None, "phase": None, "sample_count": 0, "target_count": 0,
            "answer_count": 0, "region_count": 0,
            "status_counts": {status: 0 for status in sorted(_STATUSES)},
            "ready": False,
        }

    def error(self, path: str, code: str) -> None:
        self.errors.append({"path": path, "code": code})

    def warning(self, path: str, code: str) -> None:
        self.warnings.append({"path": path, "code": code})

    def incomplete(self, path: str, code: str) -> None:
        (self.error if self.require_ready else self.warning)(path, code)

    def metadata(self, value: Any, path: str, *, allowed=None, ready_value=None):
        if value is None:
            self.incomplete(path, "missing_metadata")
            return None
        if not _nonempty_string(value) or (allowed is not None and value not in allowed):
            self.error(path, "invalid_metadata")
            return None
        if ready_value is not None and value != ready_value:
            self.incomplete(path, "metadata_not_ready")
        return value

    def manifest_assets(self, manifest: Any) -> dict:
        if not isinstance(manifest, Mapping):
            self.error("manifest", "invalid_manifest")
            return {}
        if manifest.get("schema_version") != SCHEMA_VERSION:
            self.error("manifest.schema_version", "invalid_schema_version")
        assets = manifest.get("assets")
        if not isinstance(assets, list):
            self.error("manifest.assets", "invalid_assets")
            return {}
        indexed = {}
        for index, asset in enumerate(assets):
            path = f"manifest.assets[{index}]"
            if not isinstance(asset, Mapping):
                self.error(path, "invalid_asset")
                continue
            asset_id, sha256 = asset.get("asset_id"), asset.get("sha256")
            if not isinstance(sha256, str) or not _HASH.fullmatch(sha256):
                self.error(path + ".sha256", "invalid_asset_sha256")
            if not isinstance(asset_id, str) or not isinstance(sha256, str) or asset_id != "asset_" + sha256:
                self.error(path + ".asset_id", "asset_content_id_mismatch")
            if _nonempty_string(asset_id):
                if asset_id in indexed:
                    self.error(path + ".asset_id", "duplicate_asset_id")
                else:
                    indexed[asset_id] = asset
            for dimension in ("width", "height"):
                value = asset.get(dimension)
                if not _integer(value) or value <= 0:
                    self.error(path + "." + dimension, "invalid_asset_geometry")
            byte_size = asset.get("byte_size")
            if not _integer(byte_size) or byte_size <= 0:
                self.error(path + ".byte_size", "invalid_asset_size")
            if not _nonempty_string(asset.get("media_type")) or not asset["media_type"].startswith("image/"):
                self.error(path + ".media_type", "invalid_media_type")
            kinds = asset.get("source_kinds")
            if not isinstance(kinds, list) or not kinds or any(
                not isinstance(kind, str) or kind not in {"answer_crop", "unclassified_image"} for kind in kinds
            ):
                self.error(path + ".source_kinds", "invalid_source_kinds")
            source_ids = asset.get("source_ids")
            if not isinstance(source_ids, list) or not source_ids or not all(_nonempty_string(value) for value in source_ids):
                self.error(path + ".source_ids", "invalid_source_ids")
        return indexed

    def target(self, target: Any, path: str):
        if not isinstance(target, Mapping):
            self.error(path, "invalid_target")
            return None
        question_id, sub_id = target.get("question_id"), target.get("sub_question_id")
        if not _nonempty_string(question_id) or (sub_id is not None and not _nonempty_string(sub_id)):
            self.error(path, "invalid_target_id")
            return None
        return question_id, sub_id

    def source_annotations(self, document: Mapping) -> None:
        source = document.get("source_annotations")
        path = "$.source_annotations"
        if source is None:
            self.incomplete(path, "missing_source_annotations")
            return
        if not isinstance(source, Mapping):
            self.error(path, "invalid_source_annotations")
            return
        for field in ("a_sha256", "b_sha256"):
            value = source.get(field)
            if value is None:
                self.incomplete(path + "." + field, "missing_adjudication_hash")
            elif not isinstance(value, str) or not _HASH.fullmatch(value):
                self.error(path + "." + field, "invalid_adjudication_hash")
        readers = [self.metadata(source.get(field), path + "." + field)
                   for field in ("annotator_a", "annotator_b")]
        judge = document.get("annotator_id")
        people = [person for person in readers + [judge] if _nonempty_string(person)]
        if len(set(people)) != len(people):
            self.error(path, "annotators_not_distinct")
        self.metadata(source.get("decision"), path + ".decision", allowed={"agreed", "resolved"})
        self.warning(path, "hash_declarations_not_verified")

    def regions(self, answer: Mapping, sample_assets: set[str], assets: dict, path: str) -> None:
        status, text = answer.get("status"), answer.get("student_answer_text")
        if not isinstance(status, str) or status not in _STATUSES:
            self.error(path + ".status", "invalid_answer_status")
        else:
            self.summary["status_counts"][status] += 1
        if not isinstance(text, str):
            self.error(path + ".student_answer_text", "invalid_answer_text")
        regions = answer.get("regions")
        if not isinstance(regions, list):
            self.error(path + ".regions", "invalid_regions")
            return
        self.summary["region_count"] += len(regions)
        if status == "answered" and (not _nonempty_string(text) or not regions):
            self.error(path, "answered_requires_text_and_regions")
        elif status == "blank" and (text != "" or not regions):
            self.error(path, "blank_requires_visible_empty_region")
        elif status == "unseen" and (text != "" or regions):
            self.error(path, "unseen_requires_no_region")
        elif status == "unclear" and (not isinstance(text, str) or "[无法辨认]" not in text or not regions):
            self.error(path, "unclear_requires_visible_unknown_marker")

        cursor = 0
        for index, region in enumerate(regions):
            region_path = path + f".regions[{index}]"
            if not isinstance(region, Mapping):
                self.error(region_path, "invalid_region")
                continue
            asset_id = region.get("asset_id")
            if not _nonempty_string(asset_id) or asset_id not in sample_assets:
                self.error(region_path + ".asset_id", "region_asset_outside_sample")
            asset = assets.get(asset_id) if isinstance(asset_id, str) else None
            bbox = region.get("bbox")
            if not isinstance(bbox, list) or len(bbox) != 4 or not all(_integer(value) for value in bbox):
                self.error(region_path + ".bbox", "invalid_bbox")
            else:
                x0, y0, x1, y1 = bbox
                if not (0 <= x0 < x1 and 0 <= y0 < y1):
                    self.error(region_path + ".bbox", "invalid_bbox")
                elif asset is not None and all(_integer(asset.get(dimension)) for dimension in ("width", "height")):
                    if x1 > asset["width"] or y1 > asset["height"]:
                        self.error(region_path + ".bbox", "bbox_out_of_bounds")

            start, end, region_text = region.get("start"), region.get("end"), region.get("text")
            valid_range = (
                isinstance(text, str) and _integer(start) and _integer(end)
                and 0 <= start <= end <= len(text)
                and (start < end or status == "blank")
            )
            if not valid_range:
                self.error(region_path, "invalid_character_range")
            else:
                if start != cursor:
                    self.error(region_path, "noncontiguous_character_ranges")
                if not isinstance(region_text, str) or region_text != text[start:end]:
                    self.error(region_path + ".text", "region_text_mismatch")
                cursor = end
        if isinstance(text, str) and cursor != len(text):
            self.error(path + ".regions", "incomplete_character_coverage")

    def sample(self, sample: Any, assets: dict, index: int, seen_ids: set[str]) -> None:
        path = f"$.samples[{index}]"
        if not isinstance(sample, Mapping):
            self.error(path, "invalid_sample")
            return
        sample_id = self.metadata(sample.get("sample_id"), path + ".sample_id")
        if sample_id is not None:
            if sample_id in seen_ids:
                self.error(path + ".sample_id", "duplicate_sample_id")
            seen_ids.add(sample_id)
        for field in ("student_group", "template_group"):
            self.metadata(sample.get(field), path + "." + field)
        self.metadata(sample.get("split"), path + ".split", allowed={"unassigned", "dev", "test"})
        if sample.get("split") == "unassigned":
            self.incomplete(path + ".split", "split_unassigned")
        self.metadata(sample.get("privacy_status"), path + ".privacy_status",
                      allowed={"pending_review", "approved", "rejected"}, ready_value="approved")
        self.metadata(sample.get("review_status"), path + ".review_status",
                      allowed={"pending", "adjudicated"}, ready_value="adjudicated")
        scope = self.metadata(sample.get("evaluation_scope"), path + ".evaluation_scope",
                              allowed={"crop", "page", "multi_page"})
        for field in ("source_role_confirmed", "grouping_confirmed"):
            if field not in sample:
                self.incomplete(path + "." + field, "missing_human_confirmation")
            elif not isinstance(sample[field], bool):
                self.error(path + "." + field, "invalid_human_confirmation")
            elif not sample[field]:
                self.incomplete(path + "." + field, "human_confirmation_pending")
        asset_ids = sample.get("asset_ids")
        sample_assets = set()
        if not isinstance(asset_ids, list) or not asset_ids:
            self.error(path + ".asset_ids", "invalid_sample_assets")
        else:
            for asset_index, asset_id in enumerate(asset_ids):
                if not _nonempty_string(asset_id) or asset_id not in assets:
                    self.error(path + f".asset_ids[{asset_index}]", "unknown_sample_asset")
                elif asset_id in sample_assets:
                    self.error(path + f".asset_ids[{asset_index}]", "duplicate_sample_asset")
                else:
                    sample_assets.add(asset_id)
        if scope in {"page", "multi_page"}:
            for asset_id in sample_assets:
                kinds = assets[asset_id].get("source_kinds")
                if isinstance(kinds, list) and "answer_crop" in kinds:
                    self.error(path + ".evaluation_scope", "crop_cannot_be_page")
            self.warning(path + ".evaluation_scope", "human_page_role_confirmation")
            if (scope == "page" and len(sample_assets) != 1) or (scope == "multi_page" and len(sample_assets) < 2):
                self.error(path + ".asset_ids", "scope_asset_count_mismatch")

        question_scope, answers = sample.get("question_scope"), sample.get("answers")
        targets = set()
        if not isinstance(question_scope, list):
            self.error(path + ".question_scope", "invalid_question_scope")
        else:
            self.summary["target_count"] += len(question_scope)
            if not question_scope:
                self.incomplete(path + ".question_scope", "empty_question_scope")
            for target_index, target in enumerate(question_scope):
                target_path = path + f".question_scope[{target_index}]"
                target_id = self.target(target, target_path)
                if target_id is not None:
                    if target_id in targets:
                        self.error(target_path, "duplicate_target")
                    targets.add(target_id)
        provided = set()
        if not isinstance(answers, list):
            self.error(path + ".answers", "invalid_answers")
        else:
            self.summary["answer_count"] += len(answers)
            if not answers:
                self.incomplete(path + ".answers", "empty_answers")
            for answer_index, answer in enumerate(answers):
                answer_path = path + f".answers[{answer_index}]"
                target_id = self.target(answer, answer_path)
                if target_id is not None:
                    if target_id in provided:
                        self.error(answer_path, "duplicate_answer")
                    provided.add(target_id)
                    if target_id not in targets:
                        self.error(answer_path, "answer_outside_scope")
                if isinstance(answer, Mapping):
                    self.regions(answer, sample_assets, assets, answer_path)
                    if not isinstance(answer.get("notes", ""), str):
                        self.error(answer_path + ".notes", "invalid_notes")
        for _ in sorted(targets - provided, key=lambda value: (value[0], value[1] or "")):
            self.incomplete(path + ".answers", "missing_answer")
        if not isinstance(sample.get("notes", ""), str):
            self.error(path + ".notes", "invalid_notes")


def validate_annotations(document, manifest, *, require_ready=False) -> dict:
    """Validate drafts or complete adjudications; never certify human truth.

    A blank draft can be valid while remaining unready. Non-null malformed data
    is rejected in either mode. Ready synthetic data remains synthetic: this API
    does not authorize a real-dataset freeze or verify source-file hashes.
    """
    validation = _Validation(require_ready)
    assets = validation.manifest_assets(manifest)
    if not isinstance(document, Mapping):
        validation.error("$", "invalid_document")
    else:
        if document.get("schema_version") != SCHEMA_VERSION:
            validation.error("$.schema_version", "invalid_schema_version")
        synthetic = document.get("synthetic")
        if not isinstance(synthetic, bool):
            validation.error("$.synthetic", "invalid_synthetic_flag")
        else:
            validation.summary["synthetic"] = synthetic
        phase = document.get("phase")
        if not isinstance(phase, str) or phase not in {"independent_a", "independent_b", "adjudicated"}:
            validation.error("$.phase", "invalid_phase")
        else:
            validation.summary["phase"] = phase
            if phase != "adjudicated":
                validation.incomplete("$.phase", "phase_not_adjudicated")
        validation.metadata(document.get("annotator_id"), "$.annotator_id")
        validation.source_annotations(document)
        samples = document.get("samples")
        if not isinstance(samples, list):
            validation.error("$.samples", "invalid_samples")
        else:
            validation.summary["sample_count"] = len(samples)
            if not samples:
                validation.incomplete("$.samples", "empty_samples")
            seen_ids = set()
            for index, sample in enumerate(samples):
                validation.sample(sample, assets, index, seen_ids)
    validation.warning("$", "human_independence_not_verifiable")
    validation.warning("$.samples", "visual_region_content_not_verified")
    validation.summary["ready"] = bool(require_ready and not validation.errors)
    return {"valid": not validation.errors, "errors": validation.errors,
            "warnings": validation.warnings, "summary": validation.summary}
