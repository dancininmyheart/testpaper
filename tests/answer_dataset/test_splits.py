"""Leakage tests concern connected groups, never random individual images."""

from copy import deepcopy
import hashlib

import pytest

from experiments.answer_dataset.splits import assign_splits, split_leaks


def _manifest(count=10):
    return {
        "schema_version": "answer_dataset_v1",
        "assets": [
            {"asset_id": f"asset_{index}", "sha256": hashlib.sha256(str(index).encode()).hexdigest()}
            for index in range(count)
        ],
        "summary": {},
    }


def _sample(index, *, student=None, template=None, asset=None, split="unassigned"):
    return {
        "sample_id": f"sample_{index}",
        "student_group": student or f"student_{index}",
        "template_group": template or f"template_{index}",
        "asset_ids": [asset or f"asset_{index}"],
        "split": split,
        "notes": {"editable": []},
    }


def test_shared_students_templates_and_hashes_form_transitive_components():
    manifest = _manifest(5)
    # Alias IDs deliberately prove that content grouping uses SHA, not just ID.
    manifest["assets"].append({"asset_id": "asset_alias", "sha256": manifest["assets"][0]["sha256"]})
    samples = [
        _sample(0, student="shared_student"),
        _sample(1, student="shared_student", template="shared_template"),
        _sample(2, template="shared_template"),
        _sample(3, asset="asset_alias"),
        _sample(4),
    ]

    result = assign_splits(samples, manifest)

    assert len({sample["split"] for sample in result[:4]}) == 1
    assert result[0]["split"] != result[4]["split"]
    assert split_leaks(result, manifest) == []
    assert sum(sample["split"] == "test" for sample in result) in {1, 4}


def test_fixed_seed_assignment_is_order_independent_but_preserves_return_order():
    manifest = _manifest()
    samples = [_sample(index) for index in range(10)]
    original = deepcopy(samples)

    result = assign_splits(samples, manifest, seed=1729, test_fraction=0.3)
    reversed_result = assign_splits(list(reversed(samples)), manifest, seed=1729, test_fraction=0.3)

    assert [sample["sample_id"] for sample in result] == [sample["sample_id"] for sample in samples]
    assert {s["sample_id"]: s["split"] for s in result} == {
        s["sample_id"]: s["split"] for s in reversed_result
    }
    assert sum(sample["split"] == "test" for sample in result) == 3
    assert samples == original
    result[0]["notes"]["editable"].append("changed")
    assert samples == original


def test_student_and_template_identifiers_have_different_namespaces():
    samples = [_sample(0, student="same", template="one"), _sample(1, student="two", template="same")]
    result = assign_splits(samples, _manifest(2))
    assert {sample["split"] for sample in result} == {"dev", "test"}


def test_all_assets_of_a_multi_page_sample_participate_in_grouping():
    samples = [_sample(index) for index in range(4)]
    samples[0]["asset_ids"] = ["asset_0", "asset_1"]
    samples[2]["asset_ids"] = ["asset_2", "asset_1"]
    result = assign_splits(samples, _manifest(4))
    assert len({sample["split"] for sample in result[:3]}) == 1
    assert result[0]["split"] != result[3]["split"]


@pytest.mark.parametrize("field,value", [
    ("sample_id", None), ("sample_id", " "), ("student_group", None),
    ("template_group", ""), ("asset_ids", []), ("asset_ids", ["unknown"]),
])
def test_incomplete_sample_metadata_fails_instead_of_random_fallback(field, value):
    samples = [_sample(0), _sample(1)]
    samples[0][field] = value
    with pytest.raises(ValueError):
        assign_splits(samples, _manifest(2))


def test_duplicate_sample_ids_empty_input_and_single_component_fail():
    with pytest.raises(ValueError):
        assign_splits([], _manifest())
    with pytest.raises(ValueError):
        assign_splits([_sample(0), _sample(0)], _manifest())
    with pytest.raises(ValueError):
        assign_splits([_sample(0), _sample(1, template="template_0")], _manifest())


@pytest.mark.parametrize("fraction", [-0.1, 1.1, float("nan"), float("inf"), True])
def test_invalid_fraction_is_rejected(fraction):
    with pytest.raises(ValueError):
        assign_splits([_sample(0), _sample(1)], _manifest(2), test_fraction=fraction)


def test_rounding_and_clamping_keep_both_splits_nonempty():
    samples = [_sample(index) for index in range(3)]
    for fraction, expected_test_count in [(0.01, 1), (0.99, 2)]:
        result = assign_splits(samples, _manifest(3), test_fraction=fraction)
        assert sum(sample["split"] == "test" for sample in result) == expected_test_count


def test_leak_report_covers_each_identifier_type_and_is_deterministic():
    manifest = _manifest(1)
    manifest["assets"].append({"asset_id": "asset_alias", "sha256": manifest["assets"][0]["sha256"]})
    samples = [
        _sample(0, student="S", template="T", split="dev"),
        _sample(1, student="S", template="T", asset="asset_alias", split="test"),
    ]
    expected = [
        {"kind": "sha256", "value": manifest["assets"][0]["sha256"], "splits": ["dev", "test"]},
        {"kind": "student_group", "value": "S", "splits": ["dev", "test"]},
        {"kind": "template_group", "value": "T", "splits": ["dev", "test"]},
    ]
    before = deepcopy(samples)
    assert split_leaks(samples, manifest) == expected
    assert split_leaks(list(reversed(samples)), manifest) == expected
    assert samples == before


def test_missing_groups_are_not_invented_as_one_shared_group():
    samples = [_sample(0, split="dev"), _sample(1, split="test")]
    for sample in samples:
        sample["student_group"] = None
        sample["template_group"] = ""
    assert split_leaks(samples, _manifest(2)) == []


def test_unknown_asset_prevents_a_false_clean_leak_report():
    with pytest.raises(ValueError):
        split_leaks([_sample(0, asset="unknown", split="dev")], _manifest(1))
