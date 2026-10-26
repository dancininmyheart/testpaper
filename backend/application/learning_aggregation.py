"""Deterministic exam-level descriptive aggregation; values are not predictions."""
from __future__ import annotations

from collections import defaultdict
import hashlib
from math import isfinite
from typing import Any, Callable

from backend.domain.learning_evidence import canonical_payload_hash, graded_score, timestamp, report_time

MODEL_VERSION = "student_state_v3"
CONFIG = {"within_exam": "weighted_score_fraction", "across_exams": "equal", "half_life_days": None}
CONFIG_HASH = canonical_payload_hash(CONFIG)


def report_order(report: dict) -> tuple[str, str, str]:
    return report_time(report)[0], str(report.get("project_id") or ""), str(report.get("job_id") or "")


def evidence_rows(result: dict) -> list[dict]:
    """Flatten subquestions, drop their aggregate parent, and deduplicate identity."""
    raw = result.get("answer_trace_display") or result.get("answer_trace") or []
    rows = []
    for row in raw if isinstance(raw, list) else []:
        if not isinstance(row, dict):
            continue
        children = row.get("sub_questions") or row.get("subquestions")
        if isinstance(children, list) and children:
            for child in children:
                if isinstance(child, dict):
                    inherited = {k: row[k] for k in ("skill_tags", "knowledge_points", "knowledge_tags", "skills", "skill_id") if k in row}
                    rows.append({**inherited, **child, "question_id": row.get("question_id"),
                                 "sub_question_id": child.get("sub_question_id") or child.get("question_id")})
        else:
            rows.append(row)
    parents = {str(r.get("question_id") or "") for r in rows if r.get("sub_question_id")}
    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for row in rows:
        key = str(row.get("question_id") or ""), str(row.get("sub_question_id") or "")
        if key[0] in parents and not key[1]:
            continue
        groups[key].append(row)
    output = []
    for key, group in sorted(groups.items()):
        signatures = {canonical_payload_hash({k: row.get(k) for k in (
            "score", "max_score", "is_correct", "correct", "grading_status", "review_required",
            "skill_tags", "knowledge_points", "knowledge_tags", "skills", "skill_id", "skill_weights")}) for row in group}
        output.append({**group[0], "_conflicting_duplicate": len(signatures) > 1})
    return output


def row_skills(row: dict) -> list[str]:
    skills = []
    for key in ("skill_tags", "knowledge_points", "knowledge_tags", "skills"):
        value = row.get(key)
        for item in value if isinstance(value, list) else [value]:
            if isinstance(item, dict):
                item = item.get("skill_id") or item.get("id")
            if isinstance(item, str) and item.strip():
                skills.append(item.strip())
    if not skills:
        value = row.get("skill_id") or row.get("knowledge_point")
        if value:
            skills.append(str(value))
    return sorted(set(skills))


def estimate(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
        return number if isfinite(number) and 0 <= number <= 1 else None
    except (TypeError, ValueError):
        return None


class LearningAccumulator:
    """Append an exam once; timeline construction does not reparse report prefixes."""

    def __init__(self, student_id: str, *, as_of: str, resolve_name: Callable | None = None):
        self.student_id, self.as_of, self.resolve_name = student_id, as_of, resolve_name
        self.observed: dict[str, list[dict]] = defaultdict(list)
        self.skill_totals: dict[str, dict] = defaultdict(lambda: {"value": 0.0, "count": 0, "coarse": False})
        self.previous_skills: set[str] = set()
        self.source_digest = hashlib.sha256()
        self.data_version = 0
        self.profiles: dict[str, dict] = {}
        self.literacy: dict[str, dict] = {}
        self.reports: list[dict] = []
        self.excluded: list[dict] = []
        self.weak: list[dict] = []

    def add(self, report: dict) -> None:
        self.previous_skills = set(self.observed)
        result = report.get("result") or {}
        observed_at, time_source = report_time(report)
        base = {"job_id": report.get("job_id", ""), "project_id": report.get("project_id", ""),
                "observed_at": observed_at, "time_source": time_source}
        self.reports.append({**base, "title": report.get("title", ""), "reviewed_at": report.get("reviewed_at", ""),
                             "revision": report.get("revision"),
                             "revision_id": report.get("revision_id"),
                             "evidence_hash": report.get("evidence_hash") or canonical_payload_hash(result)})
        self.source_digest.update(bytes.fromhex(canonical_payload_hash(self.reports[-1])))
        self.data_version = max(self.data_version, report.get("revision_id") or 0)
        profile = result.get("student_profile") or {}
        for field, id_keys, destination in (("mastery", ("skill_id", "id", "knowledge_id", "knowledge_point"), self.profiles),
                                             ("literacy", ("literacy_id", "dimension_id", "id"), self.literacy)):
            for item in profile.get(field) or []:
                if not isinstance(item, dict):
                    continue
                item_id = next((str(item[k]) for k in id_keys if item.get(k)), "")
                value = estimate(item.get("value", item.get("mastery", item.get("score"))))
                if not item_id or value is None:
                    continue
                name = item.get("skill_name") or item.get("name") or item.get("label") or item_id
                if self.resolve_name and field == "mastery":
                    name = self.resolve_name(item_id, name, result)
                destination[item_id] = {"value": value, "name": name, **base}
        samples: dict[str, list[dict]] = defaultdict(list)
        for row in evidence_rows(result):
            identity = {**base, "question_id": str(row.get("question_id") or ""),
                        "sub_question_id": str(row.get("sub_question_id") or "")}
            try:
                score = graded_score(row)
                reason = "not_graded" if score is None else ""
            except ValueError:
                score, reason = None, "invalid_score"
            if row.get("_conflicting_duplicate"):
                score, reason = None, "conflicting_duplicate"
            if not identity["question_id"]:
                score, reason = None, "missing_question_id"
            skills = row_skills(row)
            if score is None or not skills:
                self.excluded.append({**identity, "reason": reason or "missing_skill"})
                continue
            explicit_weights = row.get("skill_weights")
            weights = {s: 1 / len(skills) for s in skills}
            validated_weights = False
            if isinstance(explicit_weights, dict):
                parsed = {s: estimate(explicit_weights.get(s)) for s in skills}
                if all(v is not None for v in parsed.values()) and abs(sum(parsed.values()) - 1) < 1e-8:
                    weights = parsed
                    validated_weights = True
            for skill in skills:
                if weights[skill] > 0:
                    samples[skill].append({"score": score[0], "max": score[1], "weight": weights[skill],
                                           "coarse": len(skills) > 1 and not validated_weights,
                                           "binary": row.get("score") is None})
            if score[2] < .6:
                self.weak.append({**identity, "score_ratio": score[2], "skills": skills})
        for skill, rows in samples.items():
            # Binary-only items have no rubric scale. Use ratios if the exam mixes scales.
            mixed = any(r["binary"] for r in rows) and not all(r["binary"] for r in rows)
            numerator = sum(r["weight"] * (r["score"] / r["max"] if mixed else r["score"]) for r in rows)
            denominator = sum(r["weight"] * (1 if mixed else r["max"]) for r in rows)
            name = self.resolve_name(skill, "", result) if self.resolve_name else skill
            self.observed[skill].append({**base, "value": numerator / denominator, "count": len(rows),
                                         "name": name, "coarse": any(r["coarse"] for r in rows),
                                         "scale_policy": "equal_fraction_mixed_rubrics" if mixed else "rubric"})
            totals = self.skill_totals[skill]
            totals["value"] += numerator / denominator
            totals["count"] += len(rows)
            totals["coarse"] |= any(r["coarse"] for r in rows)

    def _item(self, key: str, samples: list[dict], id_key: str) -> dict:
        last = samples[-1]
        observed = id_key == "skill_id" and key in self.observed
        count = len(samples) if observed else 0
        trend = "insufficient_evidence"
        if count >= 2 and samples[-2]["observed_at"] and samples[-2]["observed_at"] < last["observed_at"]:
            delta = last["value"] - samples[-2]["value"]
            trend = "up" if delta > .05 else "down" if delta < -.05 else "stable"
            if samples[-2].get("scale_policy") != last.get("scale_policy"):
                trend = "not_comparable"
        seen, at = timestamp(last["observed_at"]), timestamp(self.as_of)
        totals = self.skill_totals[key] if observed else {"value": last["value"], "count": 0, "coarse": False}
        return {id_key: key, "name": last["name"], "value": round(totals["value"] / len(samples), 4),
                "value_kind": "observed_score" if observed else "profile_estimate", "trend": trend,
                "confidence": None, "uncertainty": None, "confidence_reason": "not_calibrated",
                "question_count": totals["count"], "assessment_count": count,
                "effective_assessment_count": float(count), "evidence_count": count,
                "last_seen_at": last["observed_at"], "last_observed_at": last["observed_at"],
                "time_source": last["time_source"], "staleness_days": max(0, (at-seen).days) if seen and at else None,
                "scale_policy": last.get("scale_policy", "profile_estimate"),
                "coarse_attribution": totals["coarse"]}

    def state(self, *, compact: bool = False) -> dict:
        mastery = [self._item(s, self.observed[s] if s in self.observed else [self.profiles[s]], "skill_id")
                   for s in sorted(self.observed.keys() | self.profiles.keys())]
        mastery.sort(key=lambda r: (r["value"], r["skill_id"]))
        literacy = [self._item(s, [self.literacy[s]], "literacy_id") for s in sorted(self.literacy)]
        observed = [r for r in mastery if r["value_kind"] == "observed_score"]
        overall = round(sum(r["value"] for r in observed) / len(observed), 4) if observed else None
        weak = [r for r in observed if r["value"] < .6]
        strong = [r for r in observed if r["value"] >= .8]
        status = "insufficient_evidence"
        if len(self.reports) >= 2:
            prior_keys = self.previous_skills
            if prior_keys:
                status = "comparable" if prior_keys == self.observed.keys() else "not_comparable"
                if any(item["trend"] == "not_comparable" for item in observed):
                    status = "not_comparable"
                if status == "comparable" and (not self.reports[-2]["observed_at"] or
                        self.reports[-1]["observed_at"] <= self.reports[-2]["observed_at"]):
                    status = "insufficient_evidence"
        return {"student_id": self.student_id, "summary": {"overall_mastery": overall,
                "overall_literacy": None, "risk_level": "unknown" if overall is None else
                "high" if overall < .55 or len(weak) >= 3 else "medium" if overall < .75 or weak else "low",
                "exam_count": len(self.reports), "weak_skill_count": len(weak), "strong_skill_count": len(strong),
                "comparison_status": status,
                "recommendations": [f"优先复习：{r['name']}" for r in weak[:3]]},
                "mastery": mastery, "literacy": literacy, "evidence": {
                    "recent_reports": list(reversed(self.reports[-5:])), "weak_questions": self.weak[-10:],
                    "excluded_observations": list(self.excluded[-10:] if compact else self.excluded),
                    "excluded_observation_count": len(self.excluded), "model_version": MODEL_VERSION,
                    "data_version": self.data_version,
                    "config_hash": CONFIG_HASH, "config": CONFIG, "source_hash": self.source_digest.hexdigest()},
                "source_report_ids": [] if compact else [r["job_id"] for r in self.reports], "source_version": MODEL_VERSION,
                "updated_at": self.as_of}


def build_learning_state(*, student_id: str, reports: list[dict], as_of: str, resolve_name: Callable | None = None) -> dict:
    accumulator = LearningAccumulator(student_id, as_of=as_of, resolve_name=resolve_name)
    for report in sorted(reports, key=report_order):
        accumulator.add(report)
    return accumulator.state()
