import json
from pathlib import Path
from backend.domain.learning_evidence import graded_score


def test_shared_synthetic_counterexample_manifest():
    manifest = json.loads((Path(__file__).parent / "fixtures" / "algorithm_counterexamples.json").read_text(encoding="utf8"))
    assert manifest["data_origin"] == "synthetic"
    for case in manifest["cases"]:
        value = graded_score(case["record"])
        assert (value[2] if value else None) == case["expected"], case["id"]
