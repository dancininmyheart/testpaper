"""Deterministic dev/test allocation of connected, manually identified groups."""

from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
import hashlib
import json
import math
import re


_SCHEMA_VERSION = "answer_dataset_v1"
_SHA256 = re.compile(r"[0-9a-fA-F]{64}\Z")
_SPLITS = {"dev", "test"}


def _nonempty_text(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _asset_hashes(manifest: dict) -> dict[str, str]:
    if not isinstance(manifest, dict) or manifest.get("schema_version") != _SCHEMA_VERSION:
        raise ValueError("Unsupported manifest schema")
    assets = manifest.get("assets")
    if not isinstance(assets, list):
        raise ValueError("Manifest assets must be a list")
    hashes = {}
    for asset in assets:
        if not isinstance(asset, dict):
            raise ValueError("Each manifest asset must be an object")
        asset_id, digest = asset.get("asset_id"), asset.get("sha256")
        if not _nonempty_text(asset_id) or asset_id in hashes:
            raise ValueError("Manifest asset IDs must be nonempty and unique")
        if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
            raise ValueError("Each manifest asset requires a SHA256")
        hashes[asset_id] = digest.lower()
    return hashes


def _sample_hashes(sample: dict, hashes: dict[str, str]) -> set[str]:
    asset_ids = sample.get("asset_ids")
    if not isinstance(asset_ids, list) or not asset_ids:
        raise ValueError("Each sample requires existing asset IDs")
    result = set()
    for asset_id in asset_ids:
        if not isinstance(asset_id, str) or asset_id not in hashes:
            raise ValueError("Sample references an unknown asset")
        result.add(hashes[asset_id])
    return result


def assign_splits(samples, manifest, *, seed=1729, test_fraction=0.3) -> list[dict]:
    """Return deep copies in input order, keeping all connected groups together.

    Components are ordered by SHA256 of the fixed seed and sorted sample IDs.
    Fractions in [0, 1] are rounded by Python's round and clamped to keep at least
    one component in each split. This balances component counts, not sample counts.
    Missing identities are errors; no per-image pseudonyms or random fallback are
    inferred here. Confirmation of identities belongs to annotation validation.
    """
    if not isinstance(samples, list) or not samples:
        raise ValueError("At least two independently grouped samples are required")
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError("Seed must be an integer")
    if (isinstance(test_fraction, bool) or not isinstance(test_fraction, (int, float))
            or not 0 <= test_fraction <= 1 or not math.isfinite(test_fraction)):
        raise ValueError("Test fraction must be finite and within [0, 1]")
    hashes = _asset_hashes(manifest)
    seen_ids = set()
    identities = []
    for sample in samples:
        if not isinstance(sample, dict):
            raise ValueError("Each sample must be an object")
        sample_id = sample.get("sample_id")
        if not _nonempty_text(sample_id) or sample_id in seen_ids:
            raise ValueError("Sample IDs must be nonempty and unique")
        seen_ids.add(sample_id)
        keys = []
        for field in ("student_group", "template_group"):
            value = sample.get(field)
            if not _nonempty_text(value):
                raise ValueError("Student and template groups must be manually assigned")
            keys.append((field, value))
        keys.extend(("sha256", digest) for digest in sorted(_sample_hashes(sample, hashes)))
        identities.append(keys)

    parents = list(range(len(samples)))

    def find(index):
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    first_owner = {}
    for index, keys in enumerate(identities):
        for key in keys:
            if key in first_owner:
                parents[find(index)] = find(first_owner[key])
            else:
                first_owner[key] = index

    components = defaultdict(list)
    for index in range(len(samples)):
        components[find(index)].append(index)
    if len(components) < 2:
        raise ValueError("All samples belong to one connected group; isolated splits are impossible")

    def component_key(indices):
        member_ids = sorted(samples[index]["sample_id"] for index in indices)
        payload = json.dumps([seed, member_ids], ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest(), member_ids

    ordered = sorted(components.values(), key=component_key)
    test_count = max(1, min(len(ordered) - 1, round(test_fraction * len(ordered))))
    result = deepcopy(samples)
    for component_index, indices in enumerate(ordered):
        for index in indices:
            result[index]["split"] = "test" if component_index < test_count else "dev"
    return result


def split_leaks(samples, manifest) -> list[dict]:
    """Report shared identifiers in dev and test; ignore unassigned/missing groups.

    Empty identity fields are left to the annotation validator and are never
    invented as one shared group. Assigned samples with unknown assets fail closed
    because image-content leakage cannot otherwise be checked.
    """
    if not isinstance(samples, list):
        raise ValueError("Samples must be a list")
    hashes = _asset_hashes(manifest)
    occurrences = defaultdict(set)
    for sample in samples:
        if not isinstance(sample, dict):
            raise ValueError("Each sample must be an object")
        split = sample.get("split")
        if split not in _SPLITS:
            continue
        for field in ("student_group", "template_group"):
            value = sample.get(field)
            if _nonempty_text(value):
                occurrences[(field, value)].add(split)
        for digest in _sample_hashes(sample, hashes):
            occurrences[("sha256", digest)].add(split)
    return [
        {"kind": kind, "value": value, "splits": sorted(splits)}
        for (kind, value), splits in sorted(occurrences.items())
        if len(splits) > 1
    ]
