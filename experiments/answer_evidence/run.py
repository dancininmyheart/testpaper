"""Reproducible controlled pilot; platform databases and prompts are never edited."""
from __future__ import annotations

import argparse
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import random
import time

from .guard import normalize_text, validate_answer
from .metrics import confidence, paired_bootstrap, summarize


ROOT = Path(__file__).resolve().parents[2]
METHODS = ("B0_current_prompt", "B1_confidence", "P0_binding_prompt_only", "P1_binding_guard",
           "A1_no_text_check", "A2_no_source_check")


def dump(path: Path, value) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)+"\n", encoding="utf-8")


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def key(answer: dict) -> tuple[str, str]:
    return str(answer.get("question_id") or ""), str(answer.get("sub_question_id") or "")


def _decision(answer: dict, public: dict, method: str) -> dict:
    kwargs = {"require_binding": method in {"P1_binding_guard", "A1_no_text_check", "A2_no_source_check"},
              "preserve_text": method != "A1_no_text_check", "check_source": method != "A2_no_source_check"}
    result = validate_answer(answer, public, **kwargs)
    if method == "B1_confidence" and confidence(answer) < .65:
        return {"accepted": False, "reasons": result["reasons"] + ["confidence_below_0.65"]}
    return result


def evaluate(case: dict, candidates: list[dict], method: str, *, call_failed=False) -> list[dict]:
    """Gold is used only here, after model generation and guard decisions."""
    grouped = {}
    for candidate in candidates:
        if isinstance(candidate, dict):
            grouped.setdefault(key(candidate), []).append(candidate)
    rows = []
    for truth in case["gold"]:
        matched = grouped.get(key(truth), [])
        duplicate = len(matched) > 1
        candidate = matched[0] if len(matched) == 1 else {}
        decision = _decision(candidate, case["public"], method) if candidate else {
            "accepted": False, "reasons": ["duplicate_output" if duplicate else "missing_output"]}
        expected_status = truth["status"]
        same_text = normalize_text(str(candidate.get("student_answer_text") or "")) == normalize_text(truth["student_answer_text"])
        same_status = candidate.get("status") == expected_status
        correct = same_status and (same_text if expected_status == "answered" else True)
        evidence = candidate.get("evidence")
        references = evidence if isinstance(evidence, list) else []
        cited = {e["block_id"] for e in references
                 if isinstance(e, dict) and isinstance(e.get("block_id"), str)}
        invalid_sources = any(not isinstance(e, dict) or not isinstance(e.get("block_id"), str)
                              for e in references)
        rows.append({"target_id": "|".join((case["case_id"], *key(truth))),
                     "case_id": case["case_id"], "family_id": case["family_id"],
                     "category": case["category"], "fault": case.get("fault", "natural_model_output"),
                     "method": method, "question_id": truth["question_id"],
                     "sub_question_id": truth.get("sub_question_id"),
                     "accepted": bool(decision["accepted"]) and not call_failed,
                     "correct": bool(correct), "confidence": confidence(candidate),
                     "content_mismatch": bool(candidate and expected_status == "answered" and not same_text),
                     "source_binding_mismatch": invalid_sources or bool(cited and cited != set(truth.get("source_ids", []))),
                     "duplicate": duplicate, "call_failed": call_failed,
                     "reasons": decision["reasons"], "candidate": candidate,
                     "gold": truth})
    return rows


def clean_candidates(case: dict) -> list[dict]:
    blocks = {b["block_id"]: b for b in case["public"]["blocks"]}
    result = []
    for truth in case["gold"]:
        row = {k: truth[k] for k in ("question_id", "status", "student_answer_text")}
        row["sub_question_id"] = truth.get("sub_question_id")
        row["confidence"] = .95
        ids = truth.get("source_ids") or []
        text = truth["student_answer_text"]
        if len(ids) == 1 and text in blocks[ids[0]]["text"]:
            row["evidence"] = [{"block_id": ids[0], "quote": text}]
        elif truth.get("source_quotes"):
            row["evidence"] = [{"block_id": source, "quote": quote}
                               for source, quote in zip(ids, truth["source_quotes"])]
        elif ids:
            # Oracle fixtures only: partition gold across actual continuous source spans.
            # Whole blocks may contain printed labels that are not part of the answer.
            remaining, spans = text, []
            for source in ids:
                quote = next((remaining[:n] for n in range(len(remaining), 0, -1)
                              if remaining[:n] in blocks[source]["text"]), None)
                if quote is None:
                    raise ValueError("clean fixture cannot be partitioned into source spans")
                spans.append({"block_id": source, "quote": quote})
                remaining = remaining[len(quote):]
            if remaining:
                raise ValueError("clean fixture contains unsupported remaining text")
            row["evidence"] = spans
        else:
            row["evidence"] = []
        result.append(row)
    return result


def injection_records(cases: list[dict]) -> list[dict]:
    """Artificial error incidence is fixed by this generator, not measured from an LLM."""
    faults = ("clean", "sign_change", "append_answer", "power_change", "no_evidence",
              "unknown_source", "fabricated_quote", "teacher_source", "wrong_binding", "upstream_error")
    records = []
    for original in cases:
        for fault in faults:
            case = deepcopy(original)
            case["fault"] = fault
            case["case_id"] += "::"+fault
            predictions = clean_candidates(case)
            eligible = [i for i, row in enumerate(predictions) if row["status"] == "answered" and row.get("evidence")]
            if fault != "clean" and not eligible:
                continue
            index = eligible[0] if eligible else 0
            row = predictions[index]
            text = row["student_answer_text"]
            if fault == "sign_change":
                row["student_answer_text"] = text.replace("-", "", 1) if "-" in text else "-"+text
            elif fault == "append_answer":
                row["student_answer_text"] += " = 42"
            elif fault == "power_change":
                row["student_answer_text"] = text.replace("^2", "^3", 1) if "^2" in text else text+"^2"
            elif fault == "no_evidence":
                row["evidence"] = []
            elif fault == "unknown_source":
                row["evidence"][0]["block_id"] = "nonexistent_source"
            elif fault == "fabricated_quote":
                row["student_answer_text"] = "UNSUPPORTED_EXPRESSION_137"
                row["evidence"][0]["quote"] = row["student_answer_text"]
            elif fault == "teacher_source":
                bid = "injected_teacher_source"
                case["public"]["blocks"].append({"block_id": bid, "page_index": 0,
                    "channel": "teacher", "text": text})
                row["evidence"] = [{"block_id": bid, "quote": text}]
            elif fault == "wrong_binding":
                if len(eligible) < 2:
                    continue
                other = predictions[eligible[1]]
                first_key, second_key = key(row), key(other)
                row["question_id"], row["sub_question_id"] = second_key
                other["question_id"], other["sub_question_id"] = first_key
            elif fault == "upstream_error":
                # Simulated hidden image truth remains in gold; both source text and quote are corrupted.
                if len(row["evidence"]) != 1:
                    continue
                quote = row["evidence"][0]["quote"]
                changed = "UPSTREAM_MISREAD_137"
                bid = row["evidence"][0]["block_id"]
                for block in case["public"]["blocks"]:
                    if block["block_id"] == bid:
                        block["text"] = block["text"].replace(quote, changed, 1)
                row["evidence"][0]["quote"] = changed
                row["student_answer_text"] = changed
            records.append({"case": case, "arm": "injected", "status": "synthetic_injection",
                            "response": {"answers": predictions}, "elapsed_seconds": 0,
                            "meter": {"model_invocations": 0, "input_tokens": 0, "output_tokens": 0}})
    return records


def analyze(records: list[dict]) -> tuple[dict, list[dict]]:
    rows, extras = [], {}
    for record in records:
        response = record.get("response")
        candidates = response.get("answers", []) if isinstance(response, dict) else []
        candidates = candidates if isinstance(candidates, list) else []
        methods = METHODS if record["arm"] == "injected" else (
            METHODS[:2] if record["arm"] == "baseline" else METHODS[2:])
        failed = record["status"] not in {"success", "synthetic_injection"}
        valid_keys = {key(g) for g in record["case"]["gold"]}
        extra_count = sum(not isinstance(c, dict) or key(c) not in valid_keys for c in candidates)
        for method in methods:
            extras[method] = extras.get(method, 0)+extra_count
            rows.extend(evaluate(record["case"], candidates, method, call_failed=failed))
    summaries = {method: {**summarize([r for r in rows if r["method"] == method]),
                           "extra_outputs": extras.get(method, 0)} for method in METHODS}
    first = [r for r in rows if r["method"] == "P0_binding_prompt_only"]
    second = [r for r in rows if r["method"] == "P1_binding_guard"]
    matrix = {}
    for fault in sorted({r["fault"] for r in rows}):
        matrix[fault] = {m: summarize([r for r in rows if r["fault"] == fault and r["method"] == m])
                         for m in METHODS}
    return {"methods": summaries, "faults": matrix,
            "primary_pair": paired_bootstrap(first, second),
            "logical_calls_attempted": sum(r["status"] not in {"synthetic_injection", "not_executed"} for r in records),
            "successful_calls": sum(r["status"] == "success" for r in records),
            "failed_or_unexecuted_calls": sum(r["status"] not in {"success", "synthetic_injection"} for r in records),
            "model_invocations": sum(r.get("meter", {}).get("model_invocations", 0) for r in records),
            "input_tokens": sum(r.get("meter", {}).get("input_tokens", 0) for r in records),
            "output_tokens": sum(r.get("meter", {}).get("output_tokens", 0) for r in records)}, rows


def build_prompt(case: dict, arm: str) -> str:
    from prompt_store import PromptStore
    public = case["public"]
    raw = [{"source": b["block_id"], "page_index": b["page_index"],
            "section_name": b["channel"], "raw_text": b["text"]} for b in public["blocks"]]
    prompt = PromptStore.answer_struct_and_align_prompt(public["questions"], raw)
    if arm == "binding":
        prompt += (
            "\nEvidence binding constraints: preserve the student's visible answer, including wrong mathematics. "
            "Do not solve the question or repair the student's mistakes. Blocks with section_name=teacher "
            "are annotations, not student answers. For each answered item add evidence: "
            '[{"block_id":"the exact source identifier", "quote":"an exact nonempty contiguous substring of its raw_text"}]. '
            "Quote student blocks only, excluding printed question labels. student_answer_text must equal "
            "the ordered concatenation of quotes, apart from whitespace and outer math delimiters. "
            "Keep numeric signs, powers, brackets, units and letter case. Multiple fragments may be cited. "
            "If no supported answer is visible, use unseen or unclear without inventing an answer. "
            "Do not create undeclared question/subquestion ids. Include confidence between 0 and 1."
        )
    return prompt


class MeasuredModel:
    def __init__(self, inner, meter):
        self.inner, self.meter = inner, meter

    def bind(self, *args, **kwargs):
        return MeasuredModel(self.inner.bind(*args, **kwargs), self.meter)

    def invoke(self, messages):
        self.meter["model_invocations"] += 1
        response = self.inner.invoke(messages)
        usage = getattr(response, "usage_metadata", None) or {}
        for name in ("input_tokens", "output_tokens"):
            value = usage.get(name)
            if isinstance(value, (int, float)) and math.isfinite(value):
                self.meter[name] += int(value)
        self.meter["usage_reported"] = self.meter.get("usage_reported", False) or bool(usage)
        return response


def invoke(case: dict, arm: str, profile: dict, timeout: int, max_tokens: int) -> dict:
    from langchain_runtime import LangChainAgentRuntime

    meter = {"model_invocations": 0, "input_tokens": 0, "output_tokens": 0, "usage_reported": False}

    class Runtime(LangChainAgentRuntime):
        def _build_model(self, **kwargs):
            return MeasuredModel(super()._build_model(**kwargs), meter)

    runtime = Runtime(base_url=profile["base_url"], api_key=profile["api_key"], model=profile["model"],
                      timeout=timeout, max_retries=0, backoff_base_sec=0,
                      min_interval_sec=float(profile.get("min_interval_sec", 0)),
                      use_responses_api=bool(profile.get("use_responses_api", False)),
                      output_version=profile.get("output_version"))
    prompt = build_prompt(case, arm)
    record = {"case": case, "arm": arm, "prompt": prompt, "prompt_sha256": digest(prompt), "meter": meter}
    started = time.perf_counter()
    try:
        raw = runtime.invoke_json(prompt=prompt, data_urls=[], max_tokens=max_tokens, enable_thinking=False,
                                  thinking="disabled", reasoning_effort=None, detail=None)
        record["raw_response"] = raw

        def invalid_constant(value):
            raise ValueError("non-finite JSON value")

        response = json.loads(raw, parse_constant=invalid_constant)
        if not isinstance(response, dict) or not isinstance(response.get("answers"), list):
            raise ValueError("expected an answers array")
        record.update(status="success", response=response)
    except Exception as exc:
        # Exceptions may contain service URLs or headers: only log class and safe HTTP code.
        status_code = getattr(exc, "status_code", None)
        record.update(status="failed", response=None, error_type=type(exc).__name__,
                      http_status=status_code if isinstance(status_code, int) else None)
    record["elapsed_seconds"] = round(time.perf_counter()-started, 6)
    return record


def live_records(cases: list[dict], args, output: Path, profile: dict) -> list[dict]:
    tasks = [(case, arm) for case in cases for arm in ("baseline", "binding")]
    random.Random(1729).shuffle(tasks)
    if len(tasks) > args.max_calls:
        raise ValueError("call budget must cover both arms for every selected case")
    records, failed_in_a_row, cursor = [], 0, 0
    circuit_open = False
    started = time.perf_counter()
    deadline = started + 900
    pool = ThreadPoolExecutor(max_workers=args.workers)
    active = {}

    def submit_one():
        nonlocal cursor
        case, arm = tasks[cursor]
        cursor += 1
        future = pool.submit(invoke, case, arm, profile, args.timeout, args.max_tokens)
        active[future] = (case, arm)

    def save(record):
        records.append(record)
        with (output/"calls.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False, allow_nan=False)+"\n")
        dump(output/"progress.json", {"pid": os.getpid(), "planned": len(tasks), "finished": len(records),
             "submitted": cursor, "elapsed_seconds": round(time.perf_counter()-started, 2)})

    try:
        while cursor < min(args.workers, len(tasks)):
            submit_one()
        while active:
            done, _ = wait(active, timeout=20, return_when=FIRST_COMPLETED)
            if not done:
                print(json.dumps({"heartbeat": True, "finished": len(records), "planned": len(tasks)}), flush=True)
            for future in done:
                case, arm = active.pop(future)
                try:
                    record = future.result()
                except Exception as exc:
                    record = {"case": case, "arm": arm, "status": "failed", "response": None,
                              "error_type": type(exc).__name__, "elapsed_seconds": 0, "meter": {}}
                save(record)
                failed_in_a_row = 0 if record["status"] == "success" else failed_in_a_row+1
                circuit_open = circuit_open or failed_in_a_row >= 4
                print(json.dumps({"finished": len(records), "planned": len(tasks), "arm": arm,
                                  "case_id": case["case_id"], "status": record["status"],
                                  "elapsed_seconds": record.get("elapsed_seconds")}), flush=True)
            if not circuit_open and time.perf_counter() < deadline:
                while len(active) < args.workers and cursor < len(tasks):
                    submit_one()
            if time.perf_counter() >= deadline:
                # Running requests have per-call timeouts; stop scheduling new requests.
                print('{"hard_deadline":true,"new_calls_stopped":true}', flush=True)
        for case, arm in tasks[cursor:]:
            save({"case": case, "arm": arm, "status": "not_executed", "response": None,
                  "reason": "failure_circuit_or_deadline", "elapsed_seconds": 0, "meter": {}})
    finally:
        pool.shutdown(wait=True, cancel_futures=True)
    return records


def write_results(output: Path, records: list[dict]) -> dict:
    metrics, rows = analyze(records)
    dump(output/"metrics.json", metrics)
    with (output/"rows.jsonl").open("w", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False)+"\n")
    lines = ["# 实验结果", "", "## Material Passport", "", "- Origin Skill: experiment-agent",
             "- Origin Mode: run", "- Verification Status: ANALYZED",
             "- Version Label: answer_evidence_pilot_v1", "", "人工构造文本场景；不代表真实手写答卷/OCR效果。", "",
             "| 方法 | 目标数 | 放行数 | 错误放行数 | 覆盖率 | 放行错误率 | 50%覆盖风险 |",
             "|---|---:|---:|---:|---:|---:|---:|"]

    def percent(value):
        return "不可达/未定义" if value is None else f"{value:.2%}"

    for method, result in metrics["methods"].items():
        risk = next(p["risk"] for p in result["risk_coverage"] if p["requested_coverage"] == .5)
        lines.append(f"| {method} | {result['targets']} | {result['accepted']} | {result['accepted_errors']} | "
                     f"{percent(result['coverage'])} | {percent(result['accepted_error_rate'])} | {percent(risk)} |")
    lines += ["", "主要比较为P1与P0的50%覆盖率风险差；不可达时不下替代性主要结论。",
              "bootstrap区间仅为经验簇重采样，零错误不等于总体零风险。",
              "", "```json", json.dumps(metrics["primary_pair"], ensure_ascii=False, indent=2), "```", "",
              f"逻辑调用已尝试：{metrics['logical_calls_attempted']}；模型invoke计数：{metrics['model_invocations']}；"
              f"成功：{metrics['successful_calls']}；失败或未执行：{metrics['failed_or_unexecuted_calls']}。",
              f"可得用量：input_tokens={metrics['input_tokens']}，output_tokens={metrics['output_tokens']}。",
              "没有报告用量的响应不应被解释为零成本，参见calls.jsonl内usage_reported。",
              "", "逐目标分子分母、故障分类、额外/重复目标、来源归属辅助指标见metrics.json与rows.jsonl。"]
    (output/"RESULTS.md").write_text("\n".join(lines)+"\n", encoding="utf-8")
    return metrics


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("offline", "live", "replay"), required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--input", type=Path)
    parser.add_argument("--split", choices=("dev", "test", "all"), default="test")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--profile", default="openai_text_gemini_3_flash")
    parser.add_argument("--max-calls", type=int, default=48)
    parser.add_argument("--timeout", type=int, default=45)
    parser.add_argument("--max-tokens", type=int, default=1200)
    parser.add_argument("--workers", type=int, default=3)
    args = parser.parse_args()
    if not 1 <= args.workers <= 3 or not 1 <= args.timeout <= 45 or not 1 <= args.max_tokens <= 1200:
        parser.error("pilot bounds: workers<=3, timeout<=45, max_tokens<=1200, all positive")
    if args.output.exists() and any(args.output.iterdir()):
        parser.error("output must be new or empty; previous runs are never overwritten")
    args.output.mkdir(parents=True, exist_ok=True)
    from .cases import build_cases
    cases = [c for c in build_cases() if args.split == "all" or c["split"] == args.split]
    if args.limit is not None:
        cases = cases[:args.limit]
    hashes = {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
              for p in (Path(__file__), Path(__file__).with_name("guard.py"), Path(__file__).with_name("cases.py"),
                        Path(__file__).with_name("metrics.py"), Path(__file__).with_name("PROTOCOL.md"))}
    manifest = {"started_at": datetime.now(timezone.utc).isoformat(), "pid": os.getpid(),
                "mode": args.mode, "split": args.split, "selected_cases": len(cases),
                "data_sha256": digest(cases), "source_sha256": hashes,
                "synthetic_only": True, "raw_student_data_used": False,
                "temperature": 0, "thinking": "disabled", "logical_call_budget": args.max_calls,
                "workers": args.workers, "timeout_seconds": args.timeout, "output_token_limit": args.max_tokens}
    if args.mode == "live":
        from tools.mineru_vlm_markdown_extract import load_env_file
        from llm_knowledge_tagger import _load_llm_profile
        load_env_file(ROOT/".env")
        profile = _load_llm_profile(ROOT/"llm_config.json", args.profile)
        manifest.update(profile=args.profile, model=profile["model"])
        dump(args.output/"manifest.json", manifest)
        records = live_records(cases, args, args.output, profile)
    elif args.mode == "offline":
        dump(args.output/"manifest.json", manifest)
        records = injection_records(cases)
        with (args.output/"calls.jsonl").open("w", encoding="utf-8") as stream:
            for record in records:
                stream.write(json.dumps(record, ensure_ascii=False, allow_nan=False)+"\n")
    else:
        if args.input is None:
            parser.error("replay requires --input")
        records = [json.loads(line) for line in (args.input/"calls.jsonl").read_text(encoding="utf-8").splitlines() if line]
        manifest.update(replay_of=str(args.input), replay_input_sha256=hashlib.sha256((args.input/"calls.jsonl").read_bytes()).hexdigest())
        dump(args.output/"manifest.json", manifest)
    metrics = write_results(args.output, records)
    print(json.dumps({"mode": args.mode, "records": len(records), "model_invocations": metrics["model_invocations"],
                      "successful_calls": metrics["successful_calls"], "output": str(args.output)}, ensure_ascii=True), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
