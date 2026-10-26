from copy import deepcopy
from types import SimpleNamespace

from experiments.answer_evidence.run import build_prompt, clean_candidates, evaluate


def case():
    return {"case_id": "independent", "family_id": "f", "category": "negative", "public": {
        "questions": [{"question_id": "Q1", "sub_questions": []}],
        "blocks": [{"block_id": "b", "channel": "student", "page_index": 0, "text": "Q1: -2"}]},
        "gold": [{"question_id": "Q1", "status": "answered", "student_answer_text": "-2", "source_ids": ["b"]}]}


def answer(text="-2"):
    return {"question_id": "Q1", "status": "answered", "student_answer_text": text,
            "confidence": .9, "evidence": [{"block_id": "b", "quote": "-2"}]}


def test_gold_never_reaches_model_prompts():
    original = case()
    changed = deepcopy(original)
    changed["gold"][0]["student_answer_text"] = "SECRET_GOLD_NEVER_SEND"
    for arm in ("baseline", "binding"):
        assert build_prompt(original, arm) == build_prompt(changed, arm)
        assert "SECRET_GOLD_NEVER_SEND" not in build_prompt(changed, arm)


def test_gold_correctness_does_not_equal_guard_acceptance():
    current = case()
    current["public"]["blocks"][0]["text"] = "Q1: 2"  # Simulated upstream misread.
    candidate = answer("2")
    candidate["evidence"][0]["quote"] = "2"
    row = evaluate(current, [candidate], "P1_binding_guard")[0]
    assert row["accepted"] is True
    assert row["correct"] is False


def test_duplicate_targets_are_rejected_without_gold_candidate_selection():
    rows = evaluate(case(), [answer("2"), answer("-2")], "B0_current_prompt")
    assert not rows[0]["accepted"]
    assert rows[0]["duplicate"]
    assert rows[0]["reasons"] == ["duplicate_output"]


def test_missing_or_failed_calls_stay_in_denominator():
    missing = evaluate(case(), [], "B0_current_prompt", call_failed=True)
    assert len(missing) == 1 and not missing[0]["accepted"]
    assert missing[0]["call_failed"]


def test_clean_multifragment_fixture_excludes_printed_labels():
    current = case()
    current["public"]["blocks"] = [
        {"block_id": "b1", "channel": "student", "page_index": 0, "text": "Q1: 2x=8,"},
        {"block_id": "b2", "channel": "student", "page_index": 1, "text": "Q1 (continued): x=4"},
    ]
    current["gold"][0].update(student_answer_text="2x=8,x=4", source_ids=["b1", "b2"])
    candidates = clean_candidates(current)
    assert candidates[0]["evidence"] == [
        {"block_id": "b1", "quote": "2x=8,"}, {"block_id": "b2", "quote": "x=4"}]
    row = evaluate(current, candidates, "P1_binding_guard")[0]
    assert row["accepted"] and row["correct"]


def test_malformed_model_source_id_is_rejected_without_crashing_analysis():
    candidate = answer()
    candidate["evidence"][0]["block_id"] = ["b"]
    row = evaluate(case(), [candidate], "P1_binding_guard")[0]
    assert not row["accepted"]
    assert "invalid_source_id" in row["reasons"]
    assert row["source_binding_mismatch"]


def test_four_consecutive_failures_latch_even_when_an_inflight_call_succeeds(monkeypatch, tmp_path):
    from experiments.answer_evidence import run

    class Future:
        def __init__(self, index, current, arm):
            self.index, self.current, self.arm = index, current, arm

        def result(self):
            return {"case": self.current, "arm": self.arm,
                    "status": "failed" if self.index <= 4 else "success", "response": None}

    class Pool:
        submitted = 0

        def __init__(self, **kwargs):
            pass

        def submit(self, function, current, arm, *args):
            self.submitted += 1
            return Future(self.submitted, current, arm)

        def shutdown(self, **kwargs):
            pass

    monkeypatch.setattr(run, "ThreadPoolExecutor", Pool)
    monkeypatch.setattr(run, "wait", lambda active, **kwargs: ({min(active, key=lambda f: f.index)}, set()))
    args = SimpleNamespace(workers=3, max_calls=8, timeout=45, max_tokens=1200)
    records = run.live_records([case() for _ in range(4)], args, tmp_path, {})
    assert sum(r["status"] == "failed" for r in records) == 4
    assert sum(r["status"] == "success" for r in records) == 2
    assert sum(r["status"] == "not_executed" for r in records) == 2
