"""Fit offline baselines once on training data and report a frozen test split."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.application.learning_model_candidates import build_prediction_samples, evaluate_models, fit_models, prepare_evaluation_split
from backend.domain.learning_evidence import canonical_payload_hash


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--split", choices=["chronological", "student", "paper"], default="chronological")
    parser.add_argument("--train-fraction", type=float, default=0.7)
    args = parser.parse_args(argv)
    exported = json.loads(args.input.read_text(encoding="utf-8"))
    expected_hash = exported.get("dataset_hash")
    if expected_hash != canonical_payload_hash({key: value for key, value in exported.items() if key != "dataset_hash"}):
        raise ValueError("dataset hash mismatch")
    samples = build_prediction_samples(exported["observations"], assessment_revisions=exported.get("assessment_revisions"))
    train, test = prepare_evaluation_split(exported["observations"], assessment_revisions=exported.get("assessment_revisions"),
                                           mode=args.split, train_fraction=args.train_fraction)
    fitted = fit_models(train)
    report = evaluate_models(fitted, test, reliability=exported.get("grading_reliability"))
    report.update(dataset_hash=expected_hash, split=args.split, train_count=len(train), test_count=len(test),
                  excluded_from_split=len(samples)-len(train)-len(test), fitted_parameters=fitted,
                  history_policy="strict_train_history", split_manifest={
                      "train_attempts": sorted(row["attempt_key"] for row in train),
                      "test_attempts": sorted(row["attempt_key"] for row in test)})
    print(json.dumps(report, ensure_ascii=False, sort_keys=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
