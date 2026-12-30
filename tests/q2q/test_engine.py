import io
import json
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from backend.infrastructure.ai.q2q import VariantEngine


def question(stem):
    return {"type": "解答题", "stem": stem, "options": [], "subquestions": []}


SOURCE = {
    "question_count": 1, "number": "1", "question": question("计算 3x + 2x"),
    "original_answer": None, "figure_refs": [], "requires_unreadable_figure": False, "issues": [],
}
SOLUTION = {"steps": ["长方形面积为 y(y+8)=y²+8y 平方米", "扣除步道后还剩 y²+8y-2y=y²+6y 平方米"],
            "answers": ["y²+6y 平方米"], "selected_options": [], "polynomial_answers": ["y^2+6*y"]}
PROFILE = {
    "points": [{"topic_id": "A1-2", "key_point": "整式的加减（合并同类项、去括号）",
                "role": "primary", "evidence": "合并同类项"}],
    "solution_outline": "合并同类项", "mathematical_relations": [], "difficulty_basis": "一步", "issues": [],
}
MULTIPLICATION = {
    "topic_id": "A1-2", "key_point": "整式的乘法（单项式与单项式、单项式与多项式、多项式与多项式）",
    "role": "essential_secondary", "evidence": "用长乘宽计算总面积",
}
REVISED = dict(PROFILE, points=[*PROFILE["points"], MULTIPLICATION])
CANDIDATE = {
    "retained_task": "合并同类项", "scenario_difference": "先用整式乘法计算总面积，再扣除步道面积",
    "question": question("长方形花园宽 y 米，长比宽多 8 米。步道占地 2y 平方米，求剩余面积并展开化简。"),
    "solution": SOLUTION, "polynomial_steps": ["y*(y+8)=y^2+8*y", "y^2+8*y-2*y=y^2+6*y"],
}


def analyze_question(payload, original=PROFILE, revised=REVISED):
    return revised if payload["inputs"]["question"] == CANDIDATE["question"] else original


def variation(payload, key=MULTIPLICATION["key_point"], steps=1):
    row = next(c for c in payload["inputs"]["candidates"] if c["新增"] == key)
    return {"candidate_id": row["id"], "insertion": "根据长宽计算总面积",
            "core_method": "展开后合并同类项", "change_type": "条件组合",
            "reconstruction": f"根据长宽与步道面积重组条件，使用{key}",
            "justification": "需先展开乘积再合并同类项", "added_steps": steps, "reading_increase": True}


RESPONSES = {
    "extract_question": SOURCE,
    "select_topics": {"topic_ids": ["A1-2"], "issues": []},
    "match_key_points": analyze_question,
    "suggest_variations": lambda payload: {"options": [variation(payload)]},
    "generate_question": CANDIDATE,
    "solve_independently": {
        "solution": SOLUTION, "polynomial_problem": {"unknowns": [], "givens": [], "targets": ["y*(y+8)-2*y"]},
        "invalid_question": False, "issues": [],
    },
    "audit_candidate": {
        "novelty_sufficient": True, "source_recoverable_after_added_step": False,
        "answers_equivalent": True, "solution_valid": True, "scenario_compliant": True,
        "conditions_complete": True, "demand_preserved": True, "issues": [], "uncertainties": [],
    },
}


@pytest.fixture
def engine(tmp_path, monkeypatch):
    from backend.infrastructure.ai.q2q import pipeline
    monkeypatch.setenv("DEMO_MOCK_MODE", "false")
    monkeypatch.setenv("Q2Q_TEXT_PROFILE", "openai_text_deepseek_v4_pro")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "not-a-real-credential")
    monkeypatch.delenv("Q2Q_VISION_PROFILE", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "fake-vision-key")
    monkeypatch.setenv("MINERU_API_KEY", "fake-mineru-key")
    monkeypatch.setenv("LLM_CONFIG_PATH", "llm_config.json")
    calls, stages, responses, vision, requests = [], [], RESPONSES.copy(), [], []

    def create(**kwargs):
        content = kwargs["messages"][-1]["content"]
        if isinstance(content, list):
            vision.append([item["image_url"]["url"] for item in content if item["type"] == "image_url"])
            content = content[0]["text"]
        payload = json.JSONDecoder().raw_decode(content)[0]
        calls.append(payload)
        requests.append(kwargs)
        response = responses[payload["task"]]
        content = response(payload) if callable(response) else response
        reason = "length" if content is None else "stop"
        choice = SimpleNamespace(message=SimpleNamespace(content=json.dumps(content)), finish_reason=reason)
        usage = SimpleNamespace(prompt_tokens=123, completion_tokens=12,
                                completion_tokens_details=SimpleNamespace(reasoning_tokens=4))
        return SimpleNamespace(choices=[choice], usage=usage)

    class Client:
        def __init__(self, **kwargs):
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=create))

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    monkeypatch.setattr(pipeline, "OpenAI", Client)
    api = VariantEngine()
    config = api.snapshot()
    assert "not-a-real-credential" not in json.dumps(config)
    assert "fake-mineru-key" not in json.dumps(config)

    def run(source=SOURCE, image=None, figure_urls=None):
        return api.run(source=source, image=image, output=tmp_path, config=config,
                       figure_urls=figure_urls,
                       progress=lambda stage, index: stages.append((stage, index)))

    return SimpleNamespace(run=run, calls=calls, stages=stages, responses=responses, config=config,
                           vision=vision, requests=requests)


FIGURE = "data:image/png;base64,Y29udHJvbGxlZA=="
DIAGRAM = dict(SOURCE, question=question("如图，两根绳长之和是多少？"),
               figure_refs=["project_figure"], requires_unreadable_figure=True)
MISSING = {"sufficient": False, "missing": ["两根绳子的长度"]}


def test_decoration_never_requires_vision_or_rewrites_source(engine, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY")
    engine.responses["check_figure_text"] = {"sufficient": True, "missing": []}
    source = dict(DIAGRAM, question=question("如图，两根绳分别长 3x 和 2x，共长多少？"))
    result = engine.run(source, figure_urls=[FIGURE])
    assert result["status"] == "passed"
    assert result["figure_check"] == {"status": "text_sufficient", "issues": [], "conditions": []}
    assert engine.calls[0]["inputs"] == {"question": source["question"]}
    assert engine.calls[1]["inputs"]["question"] == source["question"]
    assert not engine.vision


def test_figure_no_missing_conditions_placeholder_does_not_require_vision(engine):
    engine.responses["check_figure_text"] = {"sufficient": True, "missing": ["无"]}
    source = dict(DIAGRAM, question=question("如图，两根绳长分别为 3x 和 2x，求总长。"))
    result = engine.run(source, figure_urls=[FIGURE])
    assert result["status"] == "passed" and not engine.vision


def test_figure_hint_without_unreadable_flag_or_attachment_checks_text_first(engine):
    engine.responses["check_figure_text"] = {"sufficient": True, "missing": []}
    result = engine.run(dict(SOURCE, figure_refs=["marker"]))
    assert result["status"] == "passed"
    assert result["figure_check"]["status"] == "text_sufficient"
    assert not engine.vision


def test_geometry_adds_only_confirmed_conditions_to_internal_question(engine, tmp_path, monkeypatch):
    monkeypatch.setenv("Q2Q_VISION_PROFILE", "vision_tagger")
    monkeypatch.setenv("ARK_API_KEY", "fake-ark-key")
    monkeypatch.delenv("GEMINI_API_KEY")
    engine.responses["check_figure_text"] = MISSING
    conditions = ["两根绳分别标注 3x、2x"]
    engine.responses["read_figure_conditions"] = {"conditions": conditions, "issues": []}
    source = dict(DIAGRAM, question=dict(DIAGRAM["question"], options=["A. 5x"], subquestions=["总长？"]))
    result = engine.run(source, figure_urls=[FIGURE])
    assert result["figure_check"] == {"status": "supplemented", "conditions": conditions, "issues": []}
    assert result["source"] == source == json.loads((tmp_path / "source.json").read_text(encoding="utf-8"))
    assert engine.vision == [[FIGURE]]
    assert ("figure_check", 0) in engine.stages
    for call in engine.calls:
        if call["task"] == "generate_question":
            subject = call["inputs"]["source"]
            assert subject["stem"].startswith(source["question"]["stem"])
            assert conditions[0] in subject["stem"]
            assert subject["options"] == source["question"]["options"]
            assert subject["subquestions"] == source["question"]["subquestions"]
    assert any(call["task"] == "generate_question" for call in engine.calls)
    assert conditions[0] in engine.calls[2]["inputs"]["question"]["stem"]
    assert FIGURE not in json.dumps(result)
    assert all(FIGURE.encode() not in f.read_bytes() for f in tmp_path.rglob("*") if f.is_file())


@pytest.mark.parametrize("urls", [[], ["https://example.org/x.jpg"], ["C:/image.png"]])
def test_need_diagram_with_no_usable_attachment(engine, urls):
    engine.responses["check_figure_text"] = MISSING
    result = engine.run(DIAGRAM, figure_urls=urls)
    assert result["status"] == result["figure_check"]["status"] == "needs_review"
    assert result["attempts"] == 0
    assert len(engine.calls) == 1 and not engine.vision
    assert "补" in "".join(result["issues"])


def test_unconfigured_vision_profile_keeps_question_for_review(engine, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY")
    engine.responses["check_figure_text"] = MISSING
    result = engine.run(DIAGRAM, figure_urls=[FIGURE])
    assert result["status"] == result["figure_check"]["status"] == "needs_review"
    assert result["source"] == DIAGRAM and not engine.vision


@pytest.mark.parametrize("reply", [
    {"conditions": ["长度可能为 3x"], "issues": ["第二根无法辨认"]},
    {"conditions": ["目测两根绳长均为 3x"], "issues": []},
    {"conditions": ["无"], "issues": ["无"]},
    {"conditions": [], "issues": []},
    {"conditions": [FIGURE], "issues": []},
])
def test_unreliable_vision_never_enters_generation(engine, reply):
    engine.responses["check_figure_text"] = MISSING
    engine.responses["read_figure_conditions"] = reply
    result = engine.run(DIAGRAM, figure_urls=[FIGURE])
    assert engine.vision == [[FIGURE]]
    assert result["status"] == result["figure_check"]["status"] == "needs_review"
    assert result["figure_check"]["conditions"] == []
    assert not result["attempts"] and len(engine.calls) == 2
    assert FIGURE not in json.dumps(result)


def test_project_question_blind_verification_and_export(engine, tmp_path, monkeypatch):
    monkeypatch.delenv("MINERU_API_KEY")
    result = engine.run()
    assert result["status"] == "passed"
    assert result["verification"]["math_check"]["status"] == "verified"
    assert len(engine.calls) == 8
    assert engine.calls[4]["inputs"] == {"question": CANDIDATE["question"]}
    assert ("plan", 0) in engine.stages
    assert result["plan"] == engine.calls[3]["inputs"]["plan"] == engine.calls[-1]["inputs"]["plan"]
    assert result["plan"]["core_relations"] == ["展开后合并同类项"]
    assert engine.calls[3]["inputs"]["difficulty_basis"] == PROFILE["difficulty_basis"]
    assert "knowledge" not in engine.calls[3]["inputs"]
    assert result["plan"]["option"]["added"]["point_id"] == "A1-2-4"
    assert result["verification"]["plan_check"]["issues"] == []
    assert result["knowledge"]["points"][0]["point_id"] == "A1-2-3"
    assert json.loads((tmp_path / "planning.json").read_text(encoding="utf-8"))["plans"] == [result["plan"]]
    assert json.loads((tmp_path / "attempt-01/plan.json").read_text(encoding="utf-8")) == result["plan"]
    usage = json.loads((tmp_path / "run.json").read_text(encoding="utf-8"))["token_usage"]
    assert len(usage) == len(engine.calls)
    assert usage[2] == dict(task="suggest_variations", finish_reason="stop", prompt_tokens=123,
                            completion_tokens=12, reasoning_tokens=4)
    assert ("verify", 1) in engine.stages
    assert result["attempt_summaries"] == [{"attempt": 1, "status": "passed", "issues": []}]
    markdown = (tmp_path / "result.md").read_text(encoding="utf-8")
    assert SOLUTION["answers"][0] in markdown
    assert "新增次考点" in markdown and "A1-2-4" in markdown


def test_polynomial_failure_limited_to_three_attempts(engine, tmp_path):
    engine.responses["generate_question"] = dict(CANDIDATE, polynomial_steps=["y*(y+8)-2*y=y^2+7*y"])
    result = engine.run()
    assert result["status"] == "verification_failed"
    assert result["attempts"] == result["candidate_attempt"] == 3
    assert result["verification"]["math_check"]["status"] == "error"
    assert not (tmp_path / "result.md").exists()
    assert len(list(tmp_path.glob("attempt-*/verification.json"))) == 3


def test_correction_and_early_success(engine):
    def generate(payload):
        if "revision" in payload["inputs"]:
            return CANDIDATE
        return dict(CANDIDATE, polynomial_steps=[])

    engine.responses["generate_question"] = generate
    result = engine.run()
    assert result["status"] == "passed"
    assert result["attempts"] == 2
    revision = next(c["inputs"]["revision"] for c in engine.calls if "revision" in c["inputs"])
    assert revision["mode"] == "repair"
    assert sum(c["task"] == "match_key_points" for c in engine.calls) == 2
    assert sum(c["task"] == "solve_independently" for c in engine.calls) == 2


def test_verifier_rejects_a_copy_despite_positive_model_audit(engine, tmp_path):
    engine.responses["generate_question"] = dict(CANDIDATE, question=SOURCE["question"])
    result = engine.run()
    assert result["status"] == "verification_failed"
    assert "新题与原题完全重复" in result["issues"]
    assert result["verification"]["audit"]["novelty_sufficient"] is False
    assert not (tmp_path / "result.md").exists()


def test_recoverable_source_requires_rebuild_and_rejected_candidate_cannot_pass(engine, tmp_path):
    def audit(_):
        return dict(RESPONSES["audit_candidate"], source_recoverable_after_added_step=(
            sum(c["task"] == "audit_candidate" for c in engine.calls) == 1))

    engine.responses["audit_candidate"] = audit
    result = engine.run()
    assert result["status"] == "verification_failed" and result["attempts"] == 3
    first, second, third = result["attempt_summaries"]
    assert "完成新增步骤后可还原原题" in first["issues"]
    assert all(any("重复使用" in issue for issue in s["issues"]) for s in (second, third))
    revision = json.loads((tmp_path / "attempt-01/revision.json").read_text(encoding="utf-8"))
    assert revision["mode"] == "rebuild" and not revision["switch_reason"]
    assert not (tmp_path / "result.md").exists()


def test_novelty_failure_switches_to_another_reconstruction_with_same_point(engine, tmp_path):
    def suggest(payload):
        option = variation(payload)
        return {"options": [option, dict(option, reconstruction="先计算两个区域的面积差", change_type="运算结构")]}

    def generate(payload):
        if payload["inputs"]["plan"]["option"]["change_type"] == "条件组合":
            return dict(CANDIDATE, question=question("求 y(y+8)-2y 的值。"))
        return CANDIDATE

    def audit(payload):
        return dict(RESPONSES["audit_candidate"], novelty_sufficient=(
            payload["inputs"]["plan"]["option"]["change_type"] == "运算结构"))

    engine.responses.update(suggest_variations=suggest, generate_question=generate, audit_candidate=audit)
    result = engine.run()
    assert result["status"] == "passed" and result["attempts"] == 2
    revision = json.loads((tmp_path / "attempt-01/revision.json").read_text(encoding="utf-8"))
    assert revision["switch_reason"] == "题面重复，切换方案"
    assert result["plan"]["option"]["change_type"] == "运算结构"
    assert all("revision" not in c["inputs"] for c in engine.calls if c["task"] == "generate_question")


def test_truncated_plan_retries_with_shortlist_and_no_thinking(engine, tmp_path):
    def suggest(payload):
        if payload["inputs"]["max_options"] == 3:
            return None
        return {"options": [variation(payload)]}

    engine.responses["suggest_variations"] = suggest
    result = engine.run()
    assert result["status"] == "passed" and result["attempts"] == 1
    first, retry = [c["inputs"] for c in engine.calls if c["task"] == "suggest_variations"]
    assert len(first["candidates"]) == 10 and retry["candidates"] == first["candidates"][:6]
    assert retry["max_options"] == 1
    assert "extra_body" not in engine.requests[2]
    assert engine.requests[3]["extra_body"]["thinking"]["type"] == "disabled"
    record = json.loads((tmp_path / "run.json").read_text(encoding="utf-8"))
    assert record["token_usage"][2]["finish_reason"] == "length"
    assert "not-a-real-credential" not in str(record)


def test_planning_rejects_unlisted_choice_and_accepts_corrected_response(engine):
    def suggest(payload):
        item = variation(payload)
        if sum(c["task"] == "suggest_variations" for c in engine.calls) == 1:
            item["candidate_id"] = 999
        return {"options": [item]}

    engine.responses["suggest_variations"] = suggest
    assert engine.run()["status"] == "passed"
    assert sum(c["task"] == "suggest_variations" for c in engine.calls) == 2


def test_no_viable_plan_stops_before_generation(engine, tmp_path):
    engine.responses["suggest_variations"] = {"options": []}
    result = engine.run()
    assert result["stage"] == "plan" and result["status"] == "needs_review"
    assert result["attempts"] == 0 and result["plan"] is None
    assert not (tmp_path / "attempt-01").exists()


def test_no_eligible_candidates_skips_planning_model(engine, monkeypatch):
    from backend.infrastructure.ai.q2q.knowledge import KnowledgeBase

    monkeypatch.setattr(KnowledgeBase, "candidate_points", lambda self, profile: [])
    result = engine.run()
    assert result["status"] == "needs_review" and result["stage"] == "plan"
    assert [c["task"] for c in engine.calls] == ["select_topics", "match_key_points"]


def test_length_retry_still_restricts_choice_to_compact_candidates(engine, tmp_path):
    def suggest(payload):
        if payload["inputs"]["max_options"] == 3:
            return None
        return {"options": [dict(variation(payload), candidate_id=7)]}

    engine.responses["suggest_variations"] = suggest
    result = engine.run()
    assert result["status"] == "error" and result["stage"] == "plan"
    assert not (tmp_path / "result.md").exists()
    assert not any(c["task"] == "generate_question" for c in engine.calls)


def test_explicit_switch_for_structural_problem(engine, tmp_path):
    def suggest(payload):
        return {"options": [variation(payload), variation(payload, "单项式的概念（系数、次数）", steps=0)]}

    def audit(payload):
        if payload["inputs"]["plan"]["option"]["added"]["point_id"] == "A1-2-1":
            return dict(RESPONSES["audit_candidate"], switch_reason="该选点无需参与求解")
        return RESPONSES["audit_candidate"]

    def generate(payload):
        if payload["inputs"]["plan"]["option"]["added"]["point_id"] == "A1-2-1":
            return dict(CANDIDATE, question=question("化简 3y+5y"))
        return CANDIDATE

    engine.responses.update(suggest_variations=suggest, audit_candidate=audit, generate_question=generate)
    result = engine.run()
    assert result["status"] == "passed" and result["attempts"] == 2
    first, second = [c["inputs"] for c in engine.calls if c["task"] == "generate_question"]
    assert first["plan"] != second["plan"] == result["plan"]
    assert "revision" not in second
    revision = json.loads((tmp_path / "attempt-01/revision.json").read_text(encoding="utf-8"))
    assert revision["switch_reason"] == "该选点无需参与求解"


def test_exhausted_plans_keep_last_candidate_for_review(engine, tmp_path):
    engine.responses["audit_candidate"] = dict(RESPONSES["audit_candidate"], switch_reason="新增考点有捷径")
    result = engine.run()
    assert result["status"] == "needs_review" and result["attempts"] == 1
    assert "无可用备选方案" in result["issues"]
    assert result["question"] == CANDIDATE["question"] and not (tmp_path / "result.md").exists()


def test_consecutive_point_conflicts_switch_only_after_second_distinct_rejection(engine, tmp_path):
    def suggest(payload):
        return {"options": [variation(payload), variation(payload, "单项式的概念（系数、次数）", steps=0)]}

    questions = iter([question("化简 3y+5y"), question("求 2y+7y 的值"), CANDIDATE["question"]])
    engine.responses.update(suggest_variations=suggest,
                            generate_question=lambda _: dict(CANDIDATE, question=next(questions)))
    result = engine.run()
    assert result["status"] == "passed" and result["attempts"] == 3
    first, second, third = [c["inputs"] for c in engine.calls if c["task"] == "generate_question"]
    assert first["plan"] == second["plan"] != third["plan"]
    assert second["revision"]["mode"] == "rebuild" and "revision" not in third
    revision = json.loads((tmp_path / "attempt-02/revision.json").read_text(encoding="utf-8"))
    assert revision["switch_reason"] == "连续出现相同考点冲突，切换方案"


def test_interrupted_second_verification_never_reuses_previous_report(engine, tmp_path):
    def audit(_):
        if sum(c["task"] == "audit_candidate" for c in engine.calls) > 1:
            raise RuntimeError("sensitive provider error")
        return dict(RESPONSES["audit_candidate"], scenario_compliant=False)

    engine.responses["audit_candidate"] = audit
    result = engine.run()
    assert result["status"] == "error"
    assert result["candidate_attempt"] == 2
    assert result["verification"] is None
    assert "sensitive" not in json.dumps(result)
    assert not (tmp_path / "result.md").exists()


def test_image_with_multiple_questions_needs_review(engine, tmp_path, monkeypatch):
    from mineru_client import MinerUStandardClient
    engine.responses["extract_question"] = dict(SOURCE, question_count=2, question=None)
    archive = io.BytesIO()
    with ZipFile(archive, "w") as bundle:
        bundle.writestr("paper/full.md", "第一题 ![](images/1.png) 第二题")
        bundle.writestr("../../unsafe.png", b"unexpected")
    monkeypatch.setattr(MinerUStandardClient, "run_file_archive",
                        lambda self, path: ({"batch_id": "test"}, archive.getvalue()))
    result = engine.run(source=None, image=tmp_path / "image.jpg")
    assert result["status"] == "needs_review"
    assert result["candidate_attempt"] is None
    assert len(engine.calls) == 1
    assert engine.calls[0]["inputs"]["figure_references"] == ["images/1.png"]


SPACING_NOTE = ('Markdown 中的数字被空格拆分（如“2 0 2 4”），已按连续数字“2024”等处理；'
                '题号中的“0 9”已按“09”处理。')


@pytest.fixture
def run_ocr(engine, tmp_path, monkeypatch):
    from backend.infrastructure.ai.q2q import pipeline
    from backend.infrastructure.ai.q2q.models import OcrResult

    ocr = OcrResult(batch_id="spacing", markdown="0 9. 化简 1/2 0 2 4 - 1/2 0 2 3", figures=[])
    monkeypatch.setattr(pipeline, "read_image", lambda *args: ocr)

    def run(**fields):
        parsed = dict(SOURCE, number="09", question=question("化简 1/2024 - 1/2023"))
        engine.responses["extract_question"] = dict(parsed, **fields)
        return engine.run(source=None, image=tmp_path / "question.png")
    return run


def test_single_subquestion_without_parent_number_reaches_export(run_ocr, engine, tmp_path):
    original = dict(question("两根绳分别长 3x 米和 2x 米。"), subquestions=["(1) 求总长。"])
    generated = dict(question("长方形花园宽 y 米，长比宽多 8 米。步道占地 2y 平方米。"),
                     subquestions=["(1) 求剩余面积并展开化简。"])
    engine.responses["generate_question"] = dict(CANDIDATE, question=generated)
    engine.responses["match_key_points"] = lambda p: REVISED if p["inputs"]["question"] == generated else PROFILE
    result = run_ocr(number=None, question=original, issues=[
        "仅识别到小题编号“(1)”，未见大题题号，无法确认是否还有其他小问。", "缺少大题题号",
    ])
    assert result["status"] == "passed", result["issues"]
    assert result["source"]["question"] == original and result["question"] == generated
    markdown = (tmp_path / "result.md").read_text(encoding="utf-8")
    assert generated["subquestions"][0] in markdown.splitlines()


@pytest.mark.parametrize("parts,notes,expected", [
    (["(1) 求 x"], ["未见大题题号", "分母模糊"], ["分母模糊"]),
    (["(1) 求 x"], ["未见大题题号，分母模糊"], ["未见大题题号，分母模糊"]),
    (["（1）"], ["缺少大题题号"], ["小问内容为空，请核对题面"]),
    (["(1) 求 x", "(2) 求 y"], ["无法确认是否还有其他小问"], ["无法确认是否还有其他小问"]),
])
def test_numbering_filter_preserves_other_doubts(run_ocr, parts, notes, expected):
    result = run_ocr(question=dict(question("已知 x+y=1"), subquestions=parts), issues=notes)
    assert result["status"] == "needs_review" and result["issues"] == expected
    assert result["attempts"] == 0


def test_ocr_resolved_spacing_reaches_generation_and_verification(run_ocr, engine):
    result = run_ocr(issues=[SPACING_NOTE])
    assert result["status"] == "passed"
    assert result["attempts"] == 1 and ("verify", 1) in engine.stages
    assert result["issues"] == result["source"]["issues"] == []
    assert result["warnings"] == [SPACING_NOTE]
    assert engine.calls[1]["inputs"]["question"]["stem"] == "化简 1/2024 - 1/2023"


def test_ocr_warnings_are_optional_and_separate_from_review(run_ocr):
    result = run_ocr(warnings=["公式排版已规范化", "公式排版已规范化"], issues=["分母符号无法辨认"])
    assert result["status"] == "needs_review" and result["attempts"] == 0
    assert result["warnings"] == ["公式排版已规范化"]
    assert result["issues"] == ["分母符号无法辨认"]


@pytest.mark.parametrize("problem", [
    SPACING_NOTE + "但负号不确定", SPACING_NOTE.replace("“2024”", "“2021”"),
    "数字已处理，可能缺少小数点", "无法确认是否为带分数",
])
def test_ocr_ambiguous_or_modified_digits_still_block(run_ocr, problem):
    result = run_ocr(issues=[problem])
    assert result["status"] == "needs_review" and result["attempts"] == 0
    assert result["issues"] == [problem]


def test_ocr_unknown_warning_is_not_silently_accepted(run_ocr):
    result = run_ocr(warnings=["正负号不确定"])
    assert result["status"] == "needs_review" and result["issues"] == ["正负号不确定"]


def test_ocr_spacing_note_must_match_complete_number(run_ocr):
    result = run_ocr(question=question("化简 1/12024"), issues=[SPACING_NOTE])
    assert result["status"] == "needs_review"


def test_ocr_mixed_notes_only_keep_real_uncertainty_at_top(run_ocr):
    result = run_ocr(issues=["无", SPACING_NOTE, "第二项运算符不清楚", "无疑点"])
    assert result["status"] == "needs_review" and result["attempts"] == 0
    assert result["issues"] == ["第二项运算符不清楚"]
    assert result["warnings"] == [SPACING_NOTE]


def test_ocr_resolved_warning_never_bypasses_figure_check(run_ocr):
    result = run_ocr(issues=[SPACING_NOTE], requires_unreadable_figure=True)
    assert result["status"] == "needs_review" and result["attempts"] == 0
    assert len(result["issues"]) == 1 and "图形条件" in result["issues"][0]


def test_empty_issue_placeholders_do_not_force_review_or_retries(engine, run_ocr):
    for task in ("select_topics", "solve_independently", "audit_candidate"):
        engine.responses[task] = dict(RESPONSES[task], issues=[" ", "无"])
    engine.responses["match_key_points"] = lambda payload: dict(analyze_question(payload), issues=[" ", "无"])
    engine.responses["audit_candidate"]["uncertainties"] = ["无疑点"]
    result = run_ocr(issues=["无问题"], warnings=["题号格式已规范化", "数字间空格已规范化"])
    assert result["status"] == "passed" and result["attempts"] == 1
    assert result["warnings"] == ["题号格式已规范化", "数字间空格已规范化"]


def test_changed_knowledge_aborts_before_model(engine):
    engine.config["knowledge_sha256"] = "outdated"
    assert engine.run()["status"] == "error"
    assert not engine.calls


def test_project_review_does_not_require_credentials(engine, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY")
    result = engine.run(source=dict(SOURCE, requires_unreadable_figure=True))
    assert result["status"] == "needs_review"
    assert not engine.calls


def test_missing_credential_is_actionable_and_safe(engine, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY")
    result = engine.run()
    assert result["status"] == "error"
    assert "Q2Q_TEXT_PROFILE" in result["issues"][0]
    assert not engine.calls


def test_must_keep_all_original_points_and_roles(engine, tmp_path):
    original = dict(PROFILE, points=[
        *PROFILE["points"],
        dict(MULTIPLICATION, key_point="多项式的概念（项、次数、常数项）", role="primary"),
        dict(MULTIPLICATION, key_point="单项式的概念（系数、次数）"),
    ])
    engine.responses["match_key_points"] = lambda p: analyze_question(p, original=original)
    result = engine.run()
    assert result["status"] == "verification_failed"
    assert any("原主考点丢失" in text for text in result["issues"])
    assert any("必要次考点丢失" in text for text in result["issues"])
    assert not (tmp_path / "result.md").exists()


def test_same_points_trigger_feedback_then_new_point_passes(engine):
    first = dict(CANDIDATE, question=question("化简 3y+5y"))
    engine.responses["generate_question"] = lambda p: CANDIDATE if "revision" in p["inputs"] else first

    result = engine.run()
    assert result["status"] == "passed" and result["attempts"] == 2
    attempts = [call["inputs"] for call in engine.calls if call["task"] == "generate_question"]
    assert attempts[1]["plan"] == attempts[0]["plan"]
    assert attempts[1]["revision"]["previous"] == first
    assert attempts[1]["revision"]["mode"] == "rebuild"
    assert any("未按方案新增考点" in text for text in attempts[1]["revision"]["issues"])


def test_new_primary_alone_cannot_replace_all_old_primary_points(engine):
    revised = dict(PROFILE, points=[dict(MULTIPLICATION, role="primary")])
    engine.responses["match_key_points"] = lambda p: analyze_question(p, revised=revised)
    result = engine.run()
    assert result["status"] == "verification_failed"
    assert any("原主考点丢失" in text for text in result["issues"])


def test_promoting_original_secondary_does_not_count_as_new(engine):
    engine.responses["suggest_variations"] = lambda p: {"options": [variation(p, "单项式的概念（系数、次数）")]}
    revised = dict(REVISED, points=[*PROFILE["points"], dict(MULTIPLICATION, role="primary")])
    engine.responses["match_key_points"] = lambda p: analyze_question(p, original=REVISED, revised=revised)
    result = engine.run()
    assert result["status"] == "verification_failed"
    assert any("出现其他主考点" in text for text in result["issues"])
    assert any("未按方案新增考点" in text for text in result["issues"])


def test_optional_new_point_rejected_even_when_point_sets_pass(engine):
    engine.responses["audit_candidate"] = dict(RESPONSES["audit_candidate"], demand_preserved=False)
    result = engine.run()
    assert result["status"] == "verification_failed"
    assert any("新增考点的必要性" in text for text in result["issues"])


def test_uncertain_audit_stops_without_regeneration(engine):
    engine.responses["audit_candidate"] = dict(RESPONSES["audit_candidate"], uncertainties=["图形不确定"])
    result = engine.run()
    assert result["status"] == "needs_review"
    assert result["issues"] == ["图形不确定"]
    assert result["attempts"] == 1


def test_reject_blank_solution_even_if_audit_would_pass(engine):
    engine.responses["generate_question"] = dict(CANDIDATE, solution=dict(SOLUTION, answers=["  "]))
    assert engine.run()["status"] == "error"


def test_image_ocr_full_flow_enables_math_options(engine, tmp_path, monkeypatch):
    import requests

    image = tmp_path / "image.png"
    image.write_bytes(b"input")
    archive = io.BytesIO()
    with ZipFile(archive, "w") as bundle:
        bundle.writestr("full.md", "计算 3x + 2x")
    requests_seen = []

    def request(self, method, url, **kwargs):
        requests_seen.append(url)
        if url.endswith("/file-urls/batch"):
            assert kwargs["json"]["files"][0]["is_ocr"] is True
            assert kwargs["json"]["enable_formula"] is True
            data = {"batch_id": "test", "file_urls": ["upload"]}
        elif url == "upload":
            assert kwargs["data"].read() == b"input"
            return SimpleNamespace(status_code=200)
        elif url.endswith("/extract-results/batch/test"):
            data = {"extract_result": [{"state": "done", "full_zip_url": "zip"}]}
        elif url == "zip":
            return SimpleNamespace(status_code=200, content=archive.getvalue())
        else:
            raise AssertionError(url)
        return SimpleNamespace(status_code=200, json=lambda: {"code": 0, "data": data})

    monkeypatch.setattr(requests.Session, "request", request)
    result = engine.run(source=None, image=image)
    assert result["status"] == "passed", (result["issues"], requests_seen)
    assert len(engine.calls) == 9
    assert result["source"] == SOURCE
