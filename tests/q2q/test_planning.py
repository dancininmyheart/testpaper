import json

import pytest
from pydantic import ValidationError

from backend.infrastructure.ai.q2q.knowledge import KnowledgeBase
from backend.infrastructure.ai.q2q.models import KnowledgeProfile, PlanOption, Variations
from backend.infrastructure.ai.q2q.planning import build_plan, check_points, rank_options


def topic(name, grade, *keys):
    return dict(id=name, grade=grade, key_points=keys)


@pytest.fixture
def knowledge(tmp_path):
    topics = [
        topic("A", "八年级上", "加法", "减法", "乘法", "除法"),
        topic("B", "七年级下", "乘方", "开方"),
        topic("C", "八年级下", "后续内容"),
        topic("D", "七年级上、八年级上", "混合学期"),
    ]
    branches = [
        dict(name="式", topics=topics),
        dict(name="方程", topics=[topic("E", "七年级上", "解方程")]),
    ]
    path = tmp_path / "knowledge.json"
    path.write_text(json.dumps({"domains": [dict(name="代数", subdomains=branches)]}), encoding="utf-8")
    return KnowledgeBase(path)


def profile(primary=("加法",), secondary=("减法",)):
    points = [dict(topic_id="A", key_point=key, role=role, evidence=key)
              for role, keys in (("primary", primary), ("essential_secondary", secondary)) for key in keys]
    return KnowledgeProfile(points=points, solution_outline="", mathematical_relations=[],
                            difficulty_basis="", issues=[])


def option(candidate, steps=0, reading=False, *, change_type="条件组合", reconstruction=None):
    return PlanOption(added={k: candidate[k] for k in ("topic_id", "point_id", "key_point")},
                      core_method="合并同类项", change_type=change_type,
                      reconstruction=reconstruction or f"从{candidate['key_point']}中提取条件",
                      supports=candidate["supports"][0], insertion="替换一步", justification="约束条件",
                      added_steps=steps, reading_increase=reading)


def test_point_ids_and_candidates_are_scoped_to_original_primary(knowledge):
    source = profile()
    assert knowledge.check(source, ["A"]) == []
    assert [p.point_id for p in source.points] == ["A-1", "A-2"]
    candidates = knowledge.candidate_points(source)
    assert [c["point_id"] for c in candidates] == ["A-3", "A-4", "B-1", "B-2"]
    assert all([p["point_id"] for p in c["supports"]] == ["A-1"] for c in candidates)


@pytest.mark.parametrize("source_grade, candidate_grade, eligible", [
    ("八年级上 / 九年级下", "七年级下", True),
    ("八年级上/九年级下", "八年级下", False),
    ("八年级上", "七年级下/八年级上", True),
    ("八年级上", "七年级下/八年级下", False),
    ("八年级", "八年级上", True),
    ("八年级上", "八年级", False),
    ("八年级下", "八年级", True),
    ("七年级~九年级", "七年级上", True),
    ("七年级~九年级", "七年级下", False),
    ("九年级上", "七年级~九年级", False),
    ("九年级下", "七年级~九年级", True),
    ("七年级下/未知", "七年级上", False),
    ("九年级下", "七年级上/未知", False),
])
def test_candidate_latest_term_must_fit_source_earliest_term(knowledge, source_grade, candidate_grade, eligible):
    knowledge.topics["A"]["grade"] = source_grade
    knowledge.topics["B"]["grade"] = candidate_grade
    source = profile()
    assert not knowledge.check(source, ["A"])
    candidates = knowledge.candidate_points(source)
    assert any(c["topic_id"] == "B" for c in candidates) is eligible


def test_required_secondary_can_raise_term_limit_but_cannot_be_a_support(knowledge):
    knowledge.topics["B"]["grade"] = "八年级上/八年级下"
    source = profile(secondary=())
    assert not knowledge.check(source, ["A"])
    assert not any(c["topic_id"] == "B" for c in knowledge.candidate_points(source))

    source = profile(secondary=("后续内容",))
    source.points[-1].topic_id = "C"
    assert not knowledge.check(source, ["A", "C"])
    candidates = [c for c in knowledge.candidate_points(source) if c["topic_id"] == "B"]
    assert [c["point_id"] for c in candidates] == ["B-1", "B-2"]
    assert all([p["point_id"] for p in c["supports"]] == ["A-1"] for c in candidates)


def test_mismatched_id_and_repeated_reference_are_rejected(knowledge):
    source = profile(secondary=("加法", "减法"))
    source.points[-1].point_id = "A-3"
    issues = knowledge.check(source, ["A"])
    assert any("知识点重复" in issue for issue in issues)
    assert any("无法核对" in issue for issue in issues)


def test_duplicate_key_in_same_topic_cannot_receive_two_ids(tmp_path):
    path = tmp_path / "duplicate.json"
    branch = dict(name="式", topics=[topic("A", "七年级上", "乘法", "乘法")])
    path.write_text(json.dumps({"domains": [dict(name="代数", subdomains=[branch])]}), encoding="utf-8")
    with pytest.raises(ValueError, match="重复考点"):
        KnowledgeBase(path)


def test_ranking_keeps_best_per_reconstruction_and_caps_backups(knowledge):
    source = profile()
    assert not knowledge.check(source, ["A"])
    candidates = knowledge.candidate_points(source)
    same, other, earlier, last = candidates
    choices = [option(same, steps=1), option(last, steps=1), option(other, reading=True),
               option(earlier), option(same)]
    assert rank_options(choices, candidates) == [option(same), option(earlier), option(other, reading=True)]


def test_distinct_reconstructions_can_use_same_point_and_prefer_diverse_changes(knowledge):
    source = profile()
    assert not knowledge.check(source, ["A"])
    candidates = knowledge.candidate_points(source)
    first = option(candidates[0], reconstruction="重组长和宽")
    backup = option(candidates[0], reconstruction="重组面积和宽")
    indirect = option(candidates[1], change_type="间接提取")
    expression = option(candidates[2], steps=1, change_type="运算结构")
    assert rank_options([indirect, first, backup, expression], candidates) == [first, expression, indirect]
    assert rank_options([first, backup], candidates) == [first, backup]


def test_duplicate_reconstructions_ignore_whitespace_and_point_id(knowledge):
    source = profile()
    assert not knowledge.check(source, ["A"])
    candidates = knowledge.candidate_points(source)
    indirect = option(candidates[0], change_type="间接提取", reconstruction="计算 长\n和宽")
    combined = option(candidates[1], steps=1, reconstruction="计算长和宽")
    assert rank_options([indirect, combined], candidates) == [combined]


def test_plan_keeps_core_method_without_copying_source_relations(knowledge):
    source = profile()
    source.mathematical_relations = ["x+2x=3x"]
    assert not knowledge.check(source, ["A"])
    selected = option(knowledge.candidate_points(source)[0])
    assert build_plan(source, selected).core_relations == [selected.core_method]


@pytest.mark.parametrize("main, secondary, expected", [
    (("加法",), ("减法", "乘法"), (True, True, True)),
    (("减法",), ("加法", "乘法"), (False, False, True)),
    (("加法",), ("乘法",), (True, False, True)),
    (("加法", "乘法"), ("减法",), (False, False, True)),
    (("加法",), ("减法", "除法"), (True, False, False)),
    (("加法",), ("减法", "乘法", "除法"), (True, False, False)),
])
def test_only_planned_point_can_be_added_and_roles_must_match(knowledge, main, secondary, expected):
    source, revised = profile(), profile(main, secondary)
    assert not knowledge.check(source, ["A"])
    assert not knowledge.check(revised, ["A"])
    plan = build_plan(source, option(knowledge.candidate_points(source)[0]))
    result = check_points(plan, revised)
    assert (result.primary_ok, result.secondary_ok, result.added_ok) == expected
    assert bool(result.issues) == (not all(expected))


@pytest.mark.parametrize("ids", [[0], [3], [1, 2]])
def test_variation_choices_must_fit_current_shortlist_and_limit(ids):
    context = {"candidates": [{"id": 1}, {"id": 2}], "max_options": 1}
    options = [dict(candidate_id=i, insertion="步骤", justification="理由",
                    core_method="合并同类项", change_type="条件组合", reconstruction="重组长和宽",
                    added_steps=1, reading_increase=False) for i in ids]
    with pytest.raises(ValidationError):
        Variations.model_validate({"options": options}, context=context)
