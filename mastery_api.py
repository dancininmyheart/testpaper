from __future__ import annotations

import argparse
import json
import re
from datetime import timedelta
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from backend.domain.mastery_events import MODEL_VERSION, config_hash as model_config_hash, utc_timestamp
from backend.infrastructure.repositories.mastery_evidence import MasteryEvidenceRepository
from mastery_engine import (
    EngineConfig, MasteryStore, decayed_mastery, engine_config_payload, parse_time, replay_event_rows, utc_now,
)


def _parse_range(value: str) -> timedelta:
    text = value.strip().lower()
    match = re.fullmatch(r"(\d+)\s*([dhm])", text)
    if not match:
        raise ValueError("range must match <number><d|h|m>, e.g. 30d")
    amount = int(match.group(1))
    unit = match.group(2)
    try:
        if unit == "d":
            return timedelta(days=amount)
        if unit == "h":
            return timedelta(hours=amount)
        return timedelta(minutes=amount)
    except OverflowError as exc:
        raise ValueError("range is too large") from exc


def _level(mastery: float) -> str:
    if mastery >= 0.9:
        return "mastered"
    if mastery >= 0.75:
        return "high"
    if mastery >= 0.6:
        return "medium"
    if mastery >= 0.4:
        return "low"
    return "weak"


def _suggestions(weak_skills: List[Dict[str, Any]], err_dist: Dict[str, int]) -> List[str]:
    items: List[str] = []
    if err_dist.get("concept", 0) > 0:
        items.append("优先做概念回顾题与定义辨析题，先保证理解再提速。")
    if err_dist.get("calculation", 0) > 0:
        items.append("增加步骤化计算检查：每步写出中间结果并复核符号。")
    if err_dist.get("reading", 0) > 0:
        items.append("加强审题训练：圈画已知、未知和限制条件。")
    if weak_skills:
        top3 = ", ".join(s["skill_id"] for s in weak_skills[:3])
        items.append(f"本阶段优先修复薄弱知识点：{top3}。")
    if not items:
        items.append("继续保持当前练习节奏，优先做中等难度综合题。")
    return items


class MasteryApiService:
    def __init__(self, db: Any, *, owner_user_id: int, event_ledger_enabled: bool = False,
                 default_config: EngineConfig | None = None):
        self.store = MasteryStore(db, owner_user_id=owner_user_id)
        self.event_ledger_enabled = event_ledger_enabled
        self.default_config = default_config or EngineConfig()

    def close(self) -> None:
        self.store.close()

    def get_student_mastery(self, student_id: str, recent_limit: int, *, student_pk: int,
                            as_of: str | None = None, data_version: Any = None, config_hash: str | None = None) -> Dict[str, Any]:
        if self.event_ledger_enabled:
            metadata, states, evidence = self._event_view(student_pk=student_pk, as_of=as_of, data_version=data_version, config_hash=config_hash)
            return {"student_id": student_id, **metadata, "estimate_status": "estimated" if states else "unestimated",
                    "skills": self._skill_vector(states, metadata),
                    "recent_change_reasons": [self._change(row) for row in reversed(evidence[-max(1, min(100, recent_limit)):])]}
        self._require_legacy_query(as_of, data_version, config_hash)
        mastery = self.store.list_student_mastery(student_pk)
        recent = self.store.list_recent_changes(student_pk, limit=recent_limit)
        if not mastery and not recent:
            raise KeyError("student not found")
        vector = [
            {
                "skill_id": row["skill_id"],
                "mastery": round(float(row["mastery"]), 4),
                "level": _level(float(row["mastery"])),
                "last_update": row["last_update"],
                "uncertainty": row["uncertainty"],
            }
            for row in mastery
        ]
        return {
            "student_id": student_id,
            "skills": vector,
            "recent_change_reasons": recent,
        }

    def get_student_report(self, student_id: str, range_expr: str, *, student_pk: int,
                           as_of: str | None = None, data_version: Any = None, config_hash: str | None = None) -> Dict[str, Any]:
        if self.event_ledger_enabled:
            metadata, states, evidence = self._event_view(student_pk=student_pk, as_of=as_of, data_version=data_version, config_hash=config_hash)
            try:
                start = (parse_time(metadata["as_of"]) - _parse_range(range_expr)).isoformat(timespec="microseconds")
            except OverflowError as exc:
                raise ValueError("range is outside supported dates") from exc
            in_window = [row for row in evidence if start <= row["occurred_at"] <= metadata["as_of"]]
            errors: Dict[str, int] = {}
            counted = set()
            for row in in_window:
                key = (row["student_pk"], row["event_id"])
                if key not in counted:
                    err = row["evidence"]["error_type"]
                    errors[err] = errors.get(err, 0) + 1
                    counted.add(key)
            vector = self._skill_vector(states, metadata)
            weak = [row for row in vector if row["as_of_estimate"] < 0.6]
            weak.sort(key=lambda row: row["as_of_estimate"])
            points = []
            for skill in weak[:10]:
                rows = [row for row in in_window if row["skill_id"] == skill["skill_id"]]
                points.append(dict(skill, problem_count=len(rows), problem_ids=sorted({row["problem_id"] for row in rows})))
            return {"student_id": student_id, **metadata, "estimate_status": "estimated" if states else "unestimated",
                    "range_start": start, "range_end": metadata["as_of"], "error_distribution": errors,
                    "weak_points_top_n": points, "suggestions": _suggestions(weak, errors) if states else [],
                    **self._observation_counts(in_window)}
        self._require_legacy_query(as_of, data_version, config_hash)
        window = _parse_range(range_expr)
        end = utc_now()
        start = end - window
        evidence = self.store.list_student_evidence_between(student_pk, start.isoformat(), end.isoformat())
        mastery = self.store.list_student_mastery(student_pk)
        if not mastery and not evidence:
            raise KeyError("student not found")

        err_dist: Dict[str, int] = {}
        by_skill: Dict[str, Dict[str, Any]] = {}
        for item in evidence:
            err = item["evidence"]["error_type"]
            err_dist[err] = err_dist.get(err, 0) + 1
            bucket = by_skill.setdefault(item["skill_id"], {"count": 0, "problems": []})
            bucket["count"] += 1
            bucket["problems"].append(item["problem_id"])

        weak_skills = [
            {
                "skill_id": row["skill_id"],
                "mastery": round(float(row["mastery"]), 4),
                "level": _level(float(row["mastery"])),
            }
            for row in mastery
            if float(row["mastery"]) < 0.6
        ]
        weak_skills.sort(key=lambda x: x["mastery"])

        weak_points: List[Dict[str, Any]] = []
        for skill in weak_skills[:10]:
            bucket = by_skill.get(skill["skill_id"], {"count": 0, "problems": []})
            weak_points.append(
                {
                    "skill_id": skill["skill_id"],
                    "mastery": skill["mastery"],
                    "problem_count": bucket["count"],
                    "problem_ids": sorted(set(bucket["problems"]))[:10],
                }
            )
        return {
            "student_id": student_id,
            "range_start": start.isoformat(),
            "range_end": end.isoformat(),
            "error_distribution": err_dist,
            "weak_points_top_n": weak_points,
            "suggestions": _suggestions(weak_skills, err_dist),
        }

    def get_exam_analysis(self, paper_id: str, *, as_of: str | None = None, data_version: Any = None,
                          config_hash: str | None = None) -> Dict[str, Any]:
        if self.event_ledger_enabled:
            metadata, _, evidence = self._event_view(as_of=as_of, data_version=data_version, config_hash=config_hash)
            evidence = [row for row in evidence if row["source_type"] == "exam" and row["source_id"] == paper_id]
            grouped: dict[tuple[str, str, float, str], int] = {}
            for row in evidence:
                key = (row["problem_id"], row["skill_id"], row["score_ratio"], row["evidence"]["error_type"])
                grouped[key] = grouped.get(key, 0) + 1
            problems: dict[str, dict] = {}
            for (problem, skill, ratio, error), count in sorted(grouped.items()):
                problems.setdefault(problem, {"problem_id": problem, "skills": []})["skills"].append(
                    {"skill_id": skill, "source_type": "exam", "score_ratio": ratio, "count": count, "error_type": error})
            return {"paper_id": paper_id, **metadata, "problems": list(problems.values()), **self._observation_counts(evidence)}
        self._require_legacy_query(as_of, data_version, config_hash)
        rows = self.store.list_exam_analysis(paper_id)
        if not rows:
            raise KeyError("paper not found")
        grouped: Dict[str, Dict[str, Any]] = {}
        for row in rows:
            pid = row["problem_id"]
            node = grouped.setdefault(pid, {"problem_id": pid, "skills": []})
            node["skills"].append(
                {
                    "skill_id": row["skill_id"],
                    "source_type": row["source_type"],
                    "score_ratio": row["score_ratio"],
                    "count": row["n"],
                    "error_type": row["evidence"]["error_type"],
                }
            )
        return {"paper_id": paper_id, "problems": [grouped[k] for k in sorted(grouped)]}

    @staticmethod
    def _require_legacy_query(as_of: Any, data_version: Any, config_hash: Any) -> None:
        if any(value is not None for value in (as_of, data_version, config_hash)):
            raise ValueError("versioned queries require the event ledger")

    def _event_view(self, *, student_pk: int | None = None, as_of: str | None = None,
                    data_version: Any = None, config_hash: str | None = None) -> tuple[dict, dict, list]:
        at = utc_timestamp(as_of if as_of is not None else utc_now().isoformat(), "as_of")
        digest = config_hash if config_hash is not None else model_config_hash(engine_config_payload(self.default_config))
        repo = MasteryEvidenceRepository(self.store._db, owner_user_id=self.store.owner_user_id)
        with repo.read_snapshot():
            version = repo.data_version(data_version)
            stored_config = self.store._db.query_one("SELECT * FROM mastery_model_configs WHERE config_hash=?", (digest,))
            if stored_config is None or stored_config["algorithm_version"] != MODEL_VERSION:
                raise ValueError("unknown or unsupported mastery config_hash")
            config = EngineConfig(**json.loads(stored_config["config_json"]))
            engine_config_payload(config)
            rows = repo.effective_events(data_version=version, student_pk=student_pk)
            states, evidence = replay_event_rows(rows, config, as_of=at)
        # Every query uses the same event selection, model and timestamp.
        for state in states.values():
            state["as_of_estimate"] = decayed_mastery(state["recorded_mastery"], parse_time(state["last_observed_at"]),
                                                      parse_time(at), config.decay_lambda_per_day)
        return {"as_of": at, "data_version": version, "model_version": MODEL_VERSION, "config_hash": digest}, states, evidence

    @staticmethod
    def _skill_vector(states: dict, metadata: dict) -> list[dict]:
        result = []
        for state in states.values():
            recorded, estimated = round(state["recorded_mastery"], 6), round(state["as_of_estimate"], 6)
            result.append({"skill_id": state["skill_id"], "recorded_mastery": recorded, "mastery": recorded,
                           "last_observed_at": state["last_observed_at"], "last_update": state["last_observed_at"],
                           "level": _level(recorded), "as_of_estimate": estimated, "as_of_level": _level(estimated),
                           "observation_count": state["observation_count"], "uncertainty": None,
                           "uncertainty_reason": "not_calibrated"})
        return sorted(result, key=lambda row: (row["recorded_mastery"], row["skill_id"]))

    @staticmethod
    def _change(row: dict) -> dict:
        return {**row, "event_time": row["occurred_at"], "s_before": round(row["s_before"], 6), "s_after": round(row["s_after"], 6)}

    @staticmethod
    def _observation_counts(rows: list[dict]) -> dict:
        attempts = {(row["student_pk"], row["event_id"]) for row in rows if row["observation_kind"] == "attempt"}
        legacy = {(row["student_pk"], row["event_id"]) for row in rows if row["observation_kind"] == "legacy_skill_row"}
        return {"attempt_count": len(attempts), "legacy_skill_row_count": len(legacy)}


def make_handler(service: MasteryApiService):
    """Retained fail-closed compatibility handler; data requires Flask auth."""
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            healthy = urlparse(self.path).path == "/health"
            body = json.dumps({"status": "ok"} if healthy else
                              {"detail": "Use the authenticated Flask Mastery API."}).encode("utf-8")
            self.send_response(200 if healthy else 403)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt: str, *args: Any) -> None:
            return
    return Handler


def run_server(db_path: Path, host: str, port: int) -> None:
    # Reject before opening any database. Loopback HTTP still has no user
    # identity and must not expose platform data to unauthenticated callers.
    raise PermissionError("Standalone Mastery HTTP is disabled; use the authenticated Flask API.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run mastery API server.")
    parser.add_argument("--db", default="mastery.db")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    run_server(Path(args.db), args.host, args.port)


if __name__ == "__main__":
    main()
