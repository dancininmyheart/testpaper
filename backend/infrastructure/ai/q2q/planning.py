from .models import GenerationPlan, KnowledgeProfile, PlanCheck, PlanOption, PointRef


def rank_options(options: list[PlanOption], candidates: list[dict]) -> list[PlanOption]:
    order = {(c["point_id"], p["point_id"]): i
             for i, c in enumerate(candidates) for p in c["supports"]}
    ranked = []
    for option in options:
        pair = option.added.point_id, option.supports.point_id
        if pair not in order:
            continue
        score = (option.change_type == "间接提取", option.added_steps, option.reading_increase,
                 option.added.topic_id != option.supports.topic_id, order[pair])
        ranked.append((score, option))
    diverse, alternatives = {}, []
    seen = set()
    for _, option in sorted(ranked, key=lambda item: item[0]):
        key = "".join(option.reconstruction.split())
        if key in seen:
            continue
        seen.add(key)
        if option.change_type in diverse:
            alternatives.append(option)
        else:
            diverse[option.change_type] = option
    return [*diverse.values(), *alternatives][:3]


def _points(profile: KnowledgeProfile, role: str) -> list[PointRef]:
    return [PointRef(topic_id=p.topic_id, point_id=p.point_id, key_point=p.key_point)
            for p in profile.points if p.role == role]


def build_plan(profile: KnowledgeProfile, option: PlanOption) -> GenerationPlan:
    return GenerationPlan(primary=_points(profile, "primary"), secondary=_points(profile, "essential_secondary"),
                          core_relations=[option.core_method], option=option)


def check_points(plan: GenerationPlan, profile: KnowledgeProfile) -> PlanCheck:
    primary, secondary = set(plan.primary), set(plan.secondary)
    expected = {plan.option.added}
    main = set(_points(profile, "primary"))
    other = set(_points(profile, "essential_secondary"))
    added = (main | other) - (primary | secondary)
    issues = []
    for reason, points in (
        ("原主考点丢失或降级", primary - main),
        ("出现其他主考点", main - primary),
        ("必要次考点丢失或角色改变", (secondary | expected) - other),
        ("主考点被标为次考点", primary & other),
        ("意外新增考点", added - expected),
        ("未按方案新增考点", expected - added),
    ):
        issues.extend(sorted(f"{reason}：{p.point_id} {p.key_point}" for p in points))
    return PlanCheck(primary_ok=main == primary, secondary_ok=other == secondary | expected,
                     added_ok=added == expected, issues=issues)
