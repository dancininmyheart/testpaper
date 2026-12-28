import pytest

from backend.application.question_variant_source import project_sources, revise_source


def row(text, kind="solve", qid="Q1", **raw):
    return dict(question_id=qid, content=text, question_type=kind,
                raw={"problem_text_full": "stale", **raw})


def source(q):
    return project_sources([q])["Q1"][0]


def test_reviewed_stem_and_structured_subquestions_are_not_flattened():
    result = source(row("令 $a+b=2$\n求 a\n求 b", sub_questions=[{"sub_text": "求 a"}, "求 b"]))
    assert result["question"] == dict(type="解答题", stem="令 $a+b=2$", options=[],
                                      subquestions=["求 a", "求 b"])
    assert not result["issues"]
    assert result["original_answer"] is None


def test_recover_labels_from_mineru_without_splitting_coordinates():
    result = source(row("点 (1,2)\n（1）求 x\n（2）求 y"))
    assert result["question"]["subquestions"] == ["求 x", "求 y"]
    assert result["question"]["stem"] == "点 (1,2)"
    assert source(row("计算 (1) + (2)"))["question"]["subquestions"] == []
    assert source(row("已知 x。（1）求 x；（2）求 y"))["question"]["subquestions"] == ["求 x；", "求 y"]


@pytest.mark.parametrize("saved", [[], ["求 x"], ["（1）求 x"]])
def test_single_numbered_part_is_kept_once(saved):
    result = source(row("已知 x+1=2：\n（1）求 x", sub_questions=saved))
    assert not result["issues"]
    assert result["question"]["stem"] == "已知 x+1=2："
    assert result["question"]["subquestions"] == ["（1）求 x"]


def test_standalone_part_can_be_its_own_stem():
    result = source(row("(2) 计算 3x+2x"))
    assert not result["issues"]
    assert result["question"]["stem"] == "(2) 计算 3x+2x"
    assert result["question"]["subquestions"] == []


def test_single_part_exception_does_not_hide_incomplete_or_conflicting_content():
    assert source(row("已知 x+1=2：(1)"))["issues"]
    assert source(row("题干：(1) 求 x", sub_questions=["求 y"]))["issues"]
    assert source(row("题干：(1) 求 x；(3) 求 y"))["issues"]
    assert source(row("选择一项 A. 甲", "单选题"))["issues"]


def test_incomplete_options_are_reviewable_instead_of_failing_model_validation():
    result = source(row("请选择", "单选题", options=["A. 甲", ""]))
    assert result["issues"]
    assert result["question"]["options"] == ["A. 甲"]


def test_choice_needs_confirmation_and_options_appear_once():
    result = source(row("选一项 A. 甲 B. 乙", "choice", options={"A": "甲", "B": "乙"}))
    assert result["question"]["type"] == "未知"
    assert result["question"]["stem"] == "选一项"
    assert result["question"]["options"] == ["A. 甲", "B. 乙"]
    assert source(row("选一项\nA. 甲\nB. 乙", "单选题"))["question"]["options"] == ["A. 甲", "B. 乙"]


def test_siblings_use_same_full_question_and_version():
    rows = [row("公共条件"), row("第一问", qid="Q2"), row("第二问", qid="Q3")]
    for child in rows[1:]:
        child["parent_question_id"] = "Q1"
    sources = project_sources(rows)
    assert sources["Q1"] == sources["Q2"] == sources["Q3"]
    assert sources["Q1"][0]["question"]["subquestions"] == ["第一问", "第二问"]
    rows[0]["content"] = "教师已修改"
    assert sources["Q2"][1] != project_sources(rows)["Q2"][1]


def test_missing_parent_and_figure_are_not_silently_ignored():
    assert source(dict(row("求 x"), parent_question_id="missing"))["issues"]
    assert source(row("如图，求 x", image_refs=["../../file"]))["requires_unreadable_figure"]


def test_decorative_figures_do_not_make_a_complete_question_unreadable():
    q = source(row("已知 t=√(h/5)，h=50，求 t。\n![](images/scan.jpg)",
                   matched_image_ids=["scan.jpg"]))
    assert not q["requires_unreadable_figure"]
    assert q["question"]["stem"] == "已知 t=√(h/5)，h=50，求 t。"
    assert "scan.jpg" not in str(q)
    assert not source(row("求 2+3", images_on_page=["other.jpg"]))["requires_unreadable_figure"]


def test_revisions_can_retain_figure_words_and_recheck_the_conditions():
    q = source(row("如图，求 x。"))
    edited = dict(q["question"], stem="如图，直角三角形的两条直角边均为 2，求斜边 x。")
    changed = revise_source(q, edited)
    assert changed["question"] == edited and changed["figure_refs"]
    assert not changed["requires_unreadable_figure"]


def test_duplicate_mineru_content_names_only_send_one_copy_in_order():
    images = [dict(question_id="Q1", file_id=i, file_category="question_images",
                   file_name=name * 64 + ".jpg") for i, name in enumerate("abab", 1)]
    snapshot = project_sources([row("如图，求 x")], images)["Q1"]
    assert snapshot.file_ids == (1, 2)
    assert snapshot.source["figure_refs"] == ["图1", "图2"]


def test_revision_only_accepts_a_single_question_without_answer_or_metadata():
    original = source(row("问题"))
    edit = dict(type="填空题", stem="修改", options=[], subquestions=[])
    revised = revise_source(original, edit)
    assert revised["question"] == edit and original["question"]["stem"] == "问题"
    for invalid in [dict(edit, answer="5"), dict(edit, type="未知"), dict(edit, stem="  "),
                    dict(edit, options="ab"), dict(edit, type="多选题")]:
        with pytest.raises(ValueError):
            revise_source(original, invalid)
    with pytest.raises(ValueError):
        revise_source(dict(original, question_count=2), edit)
