"""Descriptive selective-prediction metrics, independent of the evidence guard."""
from __future__ import annotations

import hashlib
import math
import random
from collections import defaultdict


GRID = (0.25, 0.50, 0.75, 1.0)


def confidence(answer: dict) -> float:
    value = answer.get("confidence")
    if value is None:
        trace = answer.get("trace")
        value = trace.get("confidence") if isinstance(trace, dict) else None
    if isinstance(value, bool):
        return 0.0
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return value if math.isfinite(value) and 0 <= value <= 1 else 0.0


def _rank(row: dict) -> tuple:
    tie = hashlib.sha256(("1729|" + row["target_id"]).encode()).hexdigest()
    return -row["confidence"], tie


def risk_at(rows: list[dict], coverage: float) -> dict:
    total = len(rows)
    required = math.ceil(total * coverage)
    accepted = sorted((r for r in rows if r["accepted"]), key=_rank)
    reachable = bool(total and required and len(accepted) >= required)
    selected = accepted[:required] if reachable else []
    errors = sum(not r["correct"] for r in selected)
    return {"requested_coverage": coverage, "required": required,
            "reachable": reachable, "selected": len(selected),
            "actual_coverage": len(selected)/total if total else None,
            "errors": errors if reachable else None,
            "risk": errors/len(selected) if selected else None}


def summarize(rows: list[dict]) -> dict:
    accepted = [r for r in rows if r["accepted"]]
    errors = sum(not r["correct"] for r in accepted)
    total = len(rows)
    return {"targets": total, "accepted": len(accepted), "accepted_errors": errors,
            "coverage": len(accepted)/total if total else None,
            "accepted_error_rate": errors/len(accepted) if accepted else None,
            "wrong_release_per_target": errors/total if total else None,
            "correct_release_per_target": (len(accepted)-errors)/total if total else None,
            "content_mismatches": sum(r.get("content_mismatch", False) for r in rows),
            "source_binding_mismatches": sum(r.get("source_binding_mismatch", False) for r in rows),
            "duplicate_targets": sum(r.get("duplicate", False) for r in rows),
            "call_failure_targets": sum(r.get("call_failed", False) for r in rows),
            "risk_coverage": [risk_at(rows, c) for c in GRID]}


def paired_bootstrap(first: list[dict], second: list[dict], *, samples: int = 500) -> dict:
    """Family-paired resampling of risk(second)-risk(first), fixed 50% coverage."""
    grouped = [defaultdict(list), defaultdict(list)]
    for group, rows in zip(grouped, (first, second)):
        for row in rows:
            group[row["family_id"]].append(row)
    families = sorted(set(grouped[0]) & set(grouped[1]))
    if set(grouped[0]) != set(grouped[1]):
        raise ValueError("paired bootstrap requires identical family sets")
    rng, deltas = random.Random(1729), []
    for _ in range(samples if families else 0):
        draw = rng.choices(families, k=len(families))
        risks = [risk_at([r for family in draw for r in group[family]], .5)["risk"] for group in grouped]
        if all(value is not None for value in risks):
            deltas.append(risks[1]-risks[0])
    point = [risk_at(rows, .5)["risk"] for rows in (first, second)]
    deltas.sort()
    point_reachable = all(x is not None for x in point)
    interval = ([deltas[int(.025*(len(deltas)-1))], deltas[int(.975*(len(deltas)-1))]]
                if deltas and point_reachable else None)
    discordant = sum(any(a["accepted"] != b["accepted"] or a["correct"] != b["correct"]
                         for a, b in zip(sorted(grouped[0][f], key=lambda r:r["target_id"]),
                                         sorted(grouped[1][f], key=lambda r:r["target_id"]))) for f in families)
    return {"coverage": .5, "family_count": len(families), "resamples": samples,
            "valid_resamples": len(deltas), "unreachable_resamples": samples-len(deltas),
            "discordant_families": discordant,
            "risk_delta_second_minus_first": point[1]-point[0] if point_reachable else None,
            "empirical_percentile_95_interval": interval,
            "interval_condition": "original point and both resampled arms reachable; undefined draws excluded and counted",
            "interpretation": "exploratory clustered resampling; not a population guarantee or significance test"}
