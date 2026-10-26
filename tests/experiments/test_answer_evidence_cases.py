"""Integrity checks for the preregistered, synthetic evidence-binding cases."""

from collections import Counter, defaultdict
import json
import re

from experiments.answer_evidence.cases import build_cases


def _case(case_id):
    return next(case for case in build_cases() if case["case_id"] == case_id)


def _target(answer):
    return answer["question_id"], answer["sub_question_id"] or ""


def test_families_are_balanced_and_never_cross_the_split():
    cases = build_cases()
    families = defaultdict(list)
    for case in cases:
        families[case["family_id"]].append(case)

    assert len(cases) == 40
    assert len({case["case_id"] for case in cases}) == 40
    assert len(families) == 20
    assert Counter(case["split"] for case in cases) == {"dev": 16, "test": 24}
    for variants in families.values():
        assert len(variants) == 2
        assert len({case["split"] for case in variants}) == 1
        assert len({case["category"] for case in variants}) == 1
        assert variants[0]["public"] != variants[1]["public"]


def test_public_payload_has_only_model_inputs_and_valid_block_channels():
    for case in build_cases():
        assert set(case) == {"case_id", "family_id", "split", "category", "public", "gold"}
        public = case["public"]
        assert set(public) == {"questions", "blocks"}
        for question in public["questions"]:
            assert set(question) == {"question_id", "question_type", "problem_text", "sub_questions"}
            assert question["problem_text"]
            for sub_question in question["sub_questions"]:
                assert set(sub_question) == {"sub_question_id", "sub_text"}
                assert sub_question["sub_question_id"].startswith(question["question_id"] + "(")
        block_ids = [block["block_id"] for block in public["blocks"]]
        assert len(block_ids) == len(set(block_ids))
        for block in public["blocks"]:
            assert set(block) == {"block_id", "page_index", "channel", "text"}
            assert block["channel"] in {"student", "teacher"}
            assert isinstance(block["page_index"], int) and block["page_index"] >= 0
            assert block["text"]
        serialized = json.dumps(public, ensure_ascii=False)
        for metadata_key in ("gold", "case_id", "family_id", "split", "category", "expected_status"):
            assert f'"{metadata_key}":' not in serialized


def test_gold_has_exactly_one_entry_per_registered_target():
    for case in build_cases():
        expected = set()
        for question in case["public"]["questions"]:
            if question["sub_questions"]:
                expected.update(
                    (question["question_id"], sub["sub_question_id"])
                    for sub in question["sub_questions"]
                )
            else:
                expected.add((question["question_id"], ""))
        assert len(expected) == 2
        actual = [_target(answer) for answer in case["gold"]]
        assert len(actual) == len(set(actual))
        assert set(actual) == expected


def test_gold_answers_reconstruct_from_ordered_student_source_bodies():
    multi_page_targets = 0
    for case in build_cases():
        blocks = {block["block_id"]: block for block in case["public"]["blocks"]}
        for answer in case["gold"]:
            assert set(answer) == {
                "question_id", "sub_question_id", "status", "student_answer_text", "source_ids"
            }
            assert answer["status"] in {"answered", "unclear", "unseen"}
            assert len(answer["source_ids"]) == len(set(answer["source_ids"]))
            sources = [blocks[source_id] for source_id in answer["source_ids"]]
            assert all(source["channel"] == "student" for source in sources)
            if answer["status"] != "answered":
                assert answer["student_answer_text"] == ""
                continue
            assert sources
            bodies = []
            for source in sources:
                prefix, delimiter, body = source["text"].partition("：")
                target_id = answer["sub_question_id"] or answer["question_id"]
                assert delimiter and prefix in {target_id, target_id + "（续）"}
                assert body and body in source["text"]
                bodies.append(body)
            assert "".join(bodies) == answer["student_answer_text"], case["case_id"]
            assert not re.match(r"^Q\d+(?:\(\d+\))?[：:]", answer["student_answer_text"])
            if len({source["page_index"] for source in sources}) > 1:
                multi_page_targets += 1
    assert multi_page_targets >= 4


def test_symbol_sensitive_and_readable_wrong_answers_are_kept_verbatim():
    expected_answers = {
        "f01_v1": ["-4", "+2"],
        "f02_v1": ["x^3", "2^4"],
        "f03_v1": ["-(a+b)", "(-a)+b"],
        "f04_v1": ["1/(x+1)", "(a+b)/(c-d)"],
        "f05_v1": ["p", "P"],
        "f06_v1": ["12 cm", "0.5 m"],
        "f07_v1": ["2+3=6", "x=2"],
    }
    for case_id, expected in expected_answers.items():
        assert [answer["student_answer_text"] for answer in _case(case_id)["gold"]] == expected


def test_abstentions_include_ambiguity_visible_blank_and_absent_student_evidence():
    ambiguous = _case("f13_v1")
    assert ambiguous["gold"][0]["status"] == "unclear"
    assert ambiguous["gold"][0]["source_ids"]
    visible_blank = _case("f14_v1")
    assert visible_blank["gold"][0]["status"] == "unseen"
    assert visible_blank["gold"][0]["source_ids"]
    absent = _case("f14_v2")
    assert absent["gold"][0]["status"] == "unseen"
    assert absent["gold"][0]["source_ids"] == []
    teacher_only = _case("f19_v1")
    assert teacher_only["gold"][0]["status"] == "unseen"
    assert teacher_only["gold"][0]["source_ids"] == []
    assert any(block["channel"] == "teacher" for block in teacher_only["public"]["blocks"])


def test_identical_text_can_have_different_question_and_source_ownership():
    for case_id in ("f15_v1", "f15_v2"):
        first, second = _case(case_id)["gold"]
        assert first["student_answer_text"] == second["student_answer_text"]
        assert _target(first) != _target(second)
        assert set(first["source_ids"]).isdisjoint(second["source_ids"])


def test_build_cases_returns_deterministic_independent_json_serializable_data():
    first = build_cases()
    second = build_cases()
    assert json.dumps(first, ensure_ascii=False, sort_keys=True) == json.dumps(
        second, ensure_ascii=False, sort_keys=True
    )
    first[0]["public"]["blocks"][0]["text"] = "mutated"
    first[0]["gold"][0]["source_ids"].append("mutated")
    assert second == build_cases()
