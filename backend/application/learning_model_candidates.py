"""Small offline prediction baselines. These never change live learning state."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
import math
import random

from backend.application.learning_aggregation import LearningAccumulator

MODEL_VERSION = "learning_prediction_baselines_v1"
EPSILON = 1e-6


def _logit(value):
    value = min(1-EPSILON, max(EPSILON, value))
    return math.log(value / (1-value))


def _sigmoid(value):
    return 1 / (1 + math.exp(-max(-35.0, min(35.0, value))))


def build_prediction_samples(observations: list[dict], *, assessment_revisions: list[dict] | None = None,
                             history_attempts: set[tuple[str, str]] | None = None) -> list[dict]:
    """Target one independent attempt; features use only previously visible grades.

    Later revisions may establish the evaluation label, but cannot retroactively
    change features. Other questions from this assessment never enter its history.
    """
    grouped = defaultdict(list)
    for row in observations:
        if not isinstance(row.get("correct"), bool) or not 0 <= row.get("ratio", -1) <= 1:
            continue
        grouped[(row["student_key"], row["attempt_key"])].append(row)
    for revisions in grouped.values():
        revisions.sort(key=lambda row: (row["available_at"], row.get("revision_sequence", row.get("revision", 0)), row.get("revision_key", "")))
    manifests = defaultdict(list)
    for row in assessment_revisions or []:
        manifests[(row["student_key"], row["assessment_key"])].append(row)
    for rows in manifests.values():
        rows.sort(key=lambda row: (row["available_at"], row.get("revision_sequence", row.get("revision", 0)), row.get("revision_key", "")))

    def is_current(row, when=None):
        revisions = manifests.get((row["student_key"], row["assessment_key"]), [])
        visible = [item for item in revisions if when is None or item["available_at"] < when]
        return not revisions or bool(visible and visible[-1]["revision_key"] == row.get("revision_key"))

    output = []
    for (student, _), revisions in grouped.items():
        target = dict(revisions[-1])
        # Later grading revisions cannot rewrite the original problem mapping.
        target["skills"] = list(revisions[0].get("skills", []))
        target["reference_source"] = revisions[0].get("reference_source", "legacy_unknown")
        if not is_current(target):
            continue
        when = min(row["prediction_time"] for row in revisions)
        target["prediction_time"] = when
        relevant = []
        for (other_student, other_attempt), history in grouped.items():
            if other_student != student:
                continue
            if history_attempts is not None and (other_student, other_attempt) not in history_attempts:
                continue
            visible = [row for row in history if row["available_at"] < when and row["prediction_time"] < when
                       and row["assessment_key"] != target["assessment_key"]]
            if visible and is_current(visible[-1], when) and set(visible[-1].get("skills", [])).intersection(target.get("skills", [])):
                relevant.append(visible[-1])
        by_assessment = defaultdict(list)
        for row in relevant:
            answer = {"question_id": row["attempt_key"], "grading_status": "graded", "is_correct": row["correct"],
                      "skill_tags": row.get("skills", []), "skill_weights": row.get("skill_weights")}
            if not row.get("binary", False):
                answer.update(score=row.get("score", row["ratio"]*row.get("max_score", 1)), max_score=row.get("max_score", 1))
            by_assessment[row["assessment_key"]].append(answer)
        accumulator = LearningAccumulator(student, as_of=when)
        for assessment, answers in by_assessment.items():
            accumulator.add({"project_id": assessment, "job_id": assessment, "observed_at": when,
                             "result": {"answer_trace": answers}})
        skill_scores = [sum(item["value"] for item in values)/len(values) for skill, values in accumulator.observed.items()
                        if skill in target.get("skills", [])]
        target["history_index"] = sum(skill_scores)/len(skill_scores) if skill_scores else None
        target["history_count"] = len(relevant)
        target["history_dependencies"] = [{"student_key": row["student_key"], "attempt_key": row["attempt_key"],
                                             "revision_key": row.get("revision_key")} for row in relevant]
        target["assessment_count"] = len(by_assessment)
        target["scale_policies"] = sorted({item["scale_policy"] for values in accumulator.observed.values() for item in values})
        target["successes"] = sum(row["correct"] for row in relevant)
        target["failures"] = len(relevant) - target["successes"]
        target["gap_days"] = max(0.0, (datetime.fromisoformat(when) - datetime.fromisoformat(
            max(row["prediction_time"] for row in relevant))).total_seconds()/86400) if relevant else 0.0
        output.append(target)
    return sorted(output, key=lambda row: (row["prediction_time"], row["attempt_key"]))


def _partition_samples(samples: list[dict], *, mode="chronological", train_fraction=0.7) -> tuple[list[dict], list[dict]]:
    if not 0 < train_fraction < 1:
        raise ValueError("train_fraction must be between zero and one")
    if mode not in {"chronological", "student", "paper"}:
        raise ValueError("unknown split mode")
    if len(samples) < 2:
        raise ValueError("at least two independent observations are required")
    if mode == "chronological":
        times = sorted({row["prediction_time"] for row in samples})
        if len(times) < 2:
            raise ValueError("chronological split requires distinct observation times")
        cutoff = times[min(len(times)-1, max(1, int(len(times)*train_fraction)))]
        groups = defaultdict(list)
        for row in samples:
            groups[row["assessment_key"]].append(row)
        train, test = [], []
        for rows in groups.values():
            if all(row["prediction_time"] < cutoff for row in rows):
                train.extend(rows)
            elif all(row["prediction_time"] >= cutoff for row in rows):
                test.extend(rows)
            # A crossing assessment is excluded rather than leaking its questions.
        # Training labels also must have existed by the simulated fit time.
        train = [row for row in train if row["available_at"] < cutoff]
    else:
        key = "student_key" if mode == "student" else "assessment_key"
        groups = sorted({row[key] for row in samples})
        if len(groups) < 2:
            raise ValueError("group split requires at least two independent groups")
        training_groups = set(groups[:min(len(groups)-1, max(1, int(len(groups)*train_fraction)))])
        train = [row for row in samples if row[key] in training_groups]
        test = [row for row in samples if row[key] not in training_groups]
    if not train or not test:
        raise ValueError("no valid train/test split after temporal and grouping exclusions")
    return train, test


def _validate_history(train, test):
    allowed = {(row["student_key"], row["attempt_key"]) for row in train}
    for row in train + test:
        if any((dependency["student_key"], dependency["attempt_key"]) not in allowed
               for dependency in row.get("history_dependencies", [])):
            raise ValueError("held-out history entered features; rebuild with prepare_evaluation_split")


def split_samples(samples: list[dict], *, mode="chronological", train_fraction=0.7) -> tuple[list[dict], list[dict]]:
    train, test = _partition_samples(samples, mode=mode, train_fraction=train_fraction)
    _validate_history(train, test)
    return train, test


def prepare_evaluation_split(observations: list[dict], *, assessment_revisions: list[dict] | None = None,
                             mode="chronological", train_fraction=0.7) -> tuple[list[dict], list[dict]]:
    """Split identities first, then rebuild features with strictly training history.

    Held-out outcomes never enter training or other held-out features. This is a
    frozen test evaluation, not a prequential online-update experiment.
    """
    initial = build_prediction_samples(observations, assessment_revisions=assessment_revisions)
    train, test = _partition_samples(initial, mode=mode, train_fraction=train_fraction)
    train_ids = {(row["student_key"], row["attempt_key"]) for row in train}
    test_ids = {(row["student_key"], row["attempt_key"]) for row in test}
    rebuilt = build_prediction_samples(observations, assessment_revisions=assessment_revisions,
                                       history_attempts=train_ids)
    train = [row for row in rebuilt if (row["student_key"], row["attempt_key"]) in train_ids]
    test = [row for row in rebuilt if (row["student_key"], row["attempt_key"]) in test_ids]
    _validate_history(train, test)
    return train, test


def _features(row, prior, vocabulary=()):
    history = row.get("history_index")
    values = [1.0, _logit(prior if history is None else history),
              math.log1p(row.get("successes", 0)), math.log1p(row.get("failures", 0)),
              math.log1p(row.get("gap_days", 0))]
    tags = {"skill:" + str(skill) for skill in row.get("skills", [])}
    tags.add("source:" + str(row.get("reference_source", "legacy_unknown")))
    values.extend(float(tag in tags) for tag in vocabulary)
    return values


def _fit_logistic(features, labels, *, nonnegative_slope=False):
    weights = [0.0] * len(features[0])
    # Fixed optimizer/configuration; no validation/test labels or tuning loop.
    for _ in range(600):
        gradient = [0.0] * len(weights)
        for row, label in zip(features, labels):
            error = _sigmoid(sum(a*b for a, b in zip(weights, row))) - label
            for index, value in enumerate(row):
                gradient[index] += error*value
        for index in range(len(weights)):
            weights[index] -= 0.03*(gradient[index]/len(labels) + (0.01*weights[index] if index else 0))
        if nonnegative_slope:
            weights[1] = max(0.0, weights[1])
    return weights


def fit_models(training: list[dict]) -> dict:
    if not training or any(not isinstance(row.get("correct"), bool) for row in training):
        raise ValueError("training requires observed binary outcomes")
    labels = [float(row["correct"]) for row in training]
    prior = (sum(labels)+1)/(len(labels)+2)
    vocabulary = sorted({"skill:"+str(skill) for row in training for skill in row.get("skills", [])}
                        | {"source:"+str(row.get("reference_source", "legacy_unknown")) for row in training})
    return {"model_version": MODEL_VERSION, "prior": prior,
            "configuration": {"epsilon": EPSILON, "regularization": 0.01, "iterations": 600,
                              "learning_rate": 0.03, "history_rule": "equal_assessment_mean_score_mass_per_skill",
                              "cold_start": "training_global_prior", "difficulty": "shared_skill_intercept"},
            "B0": {"kind": "training_constant", "probability": prior},
            "B1": {"kind": "monotonic_history_logistic", "weights": _fit_logistic(
                [_features(row, prior)[:2] for row in training], labels, nonnegative_slope=True)},
            "B2": {"kind": "regularized_lkt", "vocabulary": vocabulary, "weights": _fit_logistic(
                [_features(row, prior, vocabulary) for row in training], labels)},
            "B3": {"enabled": False, "reason": "BKT parameters and identifiability require a separate experiment"}}


def _predict(fitted, name, row):
    if name == "B0":
        return fitted[name]["probability"]
    features = _features(row, fitted["prior"], fitted[name].get("vocabulary", ()))
    return _sigmoid(sum(a*b for a, b in zip(fitted[name]["weights"], features)))


def _metrics(labels, predictions):
    if not labels:
        return {"sample_count": 0, "log_loss": None, "brier": None, "auc": None, "calibration": []}
    positives, negatives = sum(labels), len(labels)-sum(labels)
    auc = (sum(float(a > b) + 0.5*float(a == b) for a, y in zip(predictions, labels) if y
               for b, z in zip(predictions, labels) if not z)/(positives*negatives)) if positives and negatives else None
    calibration = []
    for index in range(10):
        rows = [(y, p) for y, p in zip(labels, predictions) if min(9, int(p*10)) == index]
        if rows:
            calibration.append({"bin": index, "count": len(rows), "mean_probability": sum(p for _, p in rows)/len(rows),
                                "observed_correct": sum(y for y, _ in rows)/len(rows)})
    return {"sample_count": len(labels), "log_loss": sum(-y*math.log(max(EPSILON,p))-(1-y)*math.log(max(EPSILON,1-p))
            for y, p in zip(labels, predictions))/len(labels),
            "brier": sum((y-p)**2 for y, p in zip(labels, predictions))/len(labels), "auc": auc,
            "calibration": calibration}


def grading_reliability_metrics(samples: list[dict]) -> dict:
    # Deduplicate later human revisions; these labels concern grading agreement,
    # not whether the student answered correctly.
    latest = {}
    for row in samples:
        previous = latest.get(row["attempt_key"], {})
        if (row.get("available_at", ""), row.get("revision", 0)) >= (previous.get("available_at", ""), previous.get("revision", -1)):
            latest[row["attempt_key"]] = row
    rows = list(latest.values())
    covered = [row for row in rows if row.get("automatic_ratio") is not None]
    automatic_correct = [row for row in covered if row["automatic_ratio"] == 1]
    return {"sample_count": len(rows), "covered_count": len(covered),
            "rejection_rate": 1-len(covered)/len(rows) if rows else None,
            "agreement": sum(row["agrees"] for row in covered)/len(covered) if covered else None,
            "score_ratio_mae": sum(abs(row["automatic_ratio"]-row["teacher_ratio"]) for row in covered)/len(covered) if covered else None,
            "automatic_correct_count": len(automatic_correct),
            "false_correct_rate": sum(row["teacher_ratio"] < 1 for row in automatic_correct)/len(automatic_correct) if automatic_correct else None}


def evaluate_models(fitted: dict, testing: list[dict], *, reliability: list[dict] | None = None) -> dict:
    labels = [float(row["correct"]) for row in testing]
    predictions = {name: [_predict(fitted, name, row) for row in testing] for name in ("B0", "B1", "B2")}
    models = {name: _metrics(labels, values) for name, values in predictions.items()}
    strata = {}
    for name in predictions:
        strata[name] = {}
        for source in sorted({row.get("reference_source", "legacy_unknown") for row in testing}):
            indices = [i for i, row in enumerate(testing) if row.get("reference_source", "legacy_unknown") == source]
            strata[name][source] = _metrics([labels[i] for i in indices], [predictions[name][i] for i in indices])
        indices = [i for i, row in enumerate(testing) if row.get("history_index") is None]
        strata[name]["cold_start"] = _metrics([labels[i] for i in indices], [predictions[name][i] for i in indices])
    clusters = defaultdict(list)
    for i, row in enumerate(testing):
        y = labels[i]
        losses = [-y*math.log(max(EPSILON,predictions[name][i]))-(1-y)*math.log(max(EPSILON,1-predictions[name][i]))
                  for name in ("B1", "B2")]
        clusters[row["student_key"]].append(losses[1]-losses[0])
    interval = None
    if len(clusters) >= 5:
        rng, values = random.Random(1729), list(clusters.values())
        bootstraps = []
        for _ in range(300):
            sample = [delta for group in rng.choices(values, k=len(values)) for delta in group]
            bootstraps.append(sum(sample)/len(sample))
        bootstraps.sort()
        interval = [bootstraps[7], bootstraps[292]]
    return {"model_version": MODEL_VERSION, "target": "next_independent_attempt_fully_correct",
            "models": models, "strata": strata, "grading_reliability": grading_reliability_metrics(reliability or []),
            "paired_student_bootstrap_log_loss_delta_B2_minus_B1_95": interval,
            "conclusion": "not_established", "deployment_enabled": False,
            "limitations": ["No real-world improvement is established by this tool.",
                            "B0 is a training constant, not a reconstructed historical EMA.",
                            "B1 uses equal assessment weights and a global training prior; subject/grade calibration is not enabled."]}
