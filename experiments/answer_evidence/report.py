"""Build the executed pilot report from frozen artifacts; never calls a model."""
from __future__ import annotations

from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import statistics

from .cases import build_cases
from .run import digest, dump, key


ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / "outputs" / "answer_evidence_experiment"
DISCLAIMER = (
    "以下内容仅供技术整理与撰写参考，不作为法律意义上的专利文件，不构成法律意见、专利代理意见或正式专利申请文件，"
    "不具有法律效力；涉及专利申请、权利要求布局、保护范围判断、侵权风险评估及其他法律事项，"
    "请由具备资质的专利代理师或律师结合具体情况审核确认。"
)
LABELS = {
    "B0_current_prompt": "B0 当前结构化提示",
    "B1_confidence": "B1 当前提示＋置信阈值",
    "P0_binding_prompt_only": "P0 绑定提示",
    "P1_binding_guard": "P1 绑定提示＋校验",
    "A1_no_text_check": "A1 移除文本一致性",
    "A2_no_source_check": "A2 移除来源校验",
}
FAULTS = {
    "sign_change": "正负号改写", "append_answer": "追加无依据答案", "power_change": "指数改写",
    "no_evidence": "缺失引用", "unknown_source": "不存在的来源", "fabricated_quote": "伪造摘录",
    "teacher_source": "教师批注当作学生来源", "wrong_binding": "合法但错误的题目归属",
    "upstream_error": "上游转录已错、下游一致引用",
}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def read_lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def percent(value):
    return "不可达/未定义" if value is None else f"{value:.2%}"


def changed_target_summary(calls, rows):
    clean = {r["case"]["case_id"].rsplit("::", 1)[0]: {key(a): a for a in r["response"]["answers"]}
             for r in calls if r["case"]["fault"] == "clean"}
    changed = {(r["case"]["case_id"], key(a)) for r in calls for a in r["response"]["answers"]
               if r["case"]["fault"] != "clean"
               and a != clean[r["case"]["case_id"].rsplit("::", 1)[0]].get(key(a))}
    summary = {}
    for fault in FAULTS:
        selected = [r for r in rows if r["fault"] == fault and r["method"] == "P1_binding_guard"
                    and (r["case_id"], key(r)) in changed]
        summary[fault] = {
            "mutated_targets": len(selected), "blocked": sum(not r["accepted"] for r in selected),
            "passed": sum(r["accepted"] for r in selected),
            "text_errors_passed": sum(r["accepted"] and not r["correct"] for r in selected),
            "source_errors_passed": sum(r["accepted"] and r["source_binding_mismatch"] for r in selected),
        }
    return summary


def method_table(metrics):
    lines = ["| 方法 | 全部目标 | 放行 | 文本不一致且放行 | 覆盖率 | 放行文本错误率 | 50%覆盖风险 |",
             "|---|---:|---:|---:|---:|---:|---:|"]
    for name, result in metrics["methods"].items():
        risk = next(p["risk"] for p in result["risk_coverage"] if p["requested_coverage"] == .5)
        lines.append(f"| {LABELS[name]} | {result['targets']} | {result['accepted']} | "
                     f"{result['accepted_errors']} | {percent(result['coverage'])} | "
                     f"{percent(result['accepted_error_rate'])} | {percent(risk)} |")
    return "\n".join(lines)


def plot_metrics(offline, live):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.font_manager import fontManager
    font = Path("C:/Windows/Fonts/msyh.ttc")
    if font.exists():
        fontManager.addfont(str(font))
        plt.rcParams["font.family"] = "Microsoft YaHei"
    plt.rcParams["axes.unicode_minus"] = False
    fig, axes = plt.subplots(1, 2, figsize=(11.8, 4.4), layout="constrained")
    for ax, data, title in zip(axes, (offline, live), ("E1：受控故障注入", "E2：真实模型处理人工文本")):
        for method, color, marker, style in (
            ("B0_current_prompt", "#586779", "s", ":"),
            ("P0_binding_prompt_only", "#c47328", "x", "--"),
            ("P1_binding_guard", "#087e8b", "o", "-"),
        ):
            points = data["methods"][method]["risk_coverage"]
            ax.plot([100*p["actual_coverage"] for p in points if p["reachable"]],
                    [100*p["risk"] for p in points if p["reachable"]],
                    color=color, marker=marker, linestyle=style, markersize=7,
                    markerfacecolor="none", label=LABELS[method])
        ax.set(title=title, xlabel="自动放行覆盖率（%）", ylabel="放行文本不一致比例（%）",
               xlim=(20, 105), ylim=(-1, 45 if data is offline else 6))
        ax.axvline(50, color="#9aa5b1", linewidth=.8, alpha=.7)
        ax.grid(alpha=.2)
        ax.legend(fontsize=8, loc="upper right")
    fig.suptitle("固定覆盖率比较；不可达点不绘制。重合曲线表示本轮未区分出效果。", fontsize=11)
    fig.savefig(OUTPUT/"risk_coverage.png", dpi=180)
    fig.savefig(OUTPUT/"risk_coverage.svg")
    plt.close(fig)


def main():
    offline_dir, live_dir = OUTPUT/"offline_v3", OUTPUT/"live_v1"
    offline, live = [read_json(p/"metrics.json") for p in (offline_dir, live_dir)]
    offline_rows, live_rows = [read_lines(p/"rows.jsonl") for p in (offline_dir, live_dir)]
    offline_calls, live_calls = [read_lines(p/"calls.jsonl") for p in (offline_dir, live_dir)]
    manifest = read_json(live_dir/"manifest.json")
    preflight = read_json(OUTPUT/"preflight_v1"/"metrics.json")
    progress = read_json(live_dir/"progress.json")
    faults = changed_target_summary(offline_calls, offline_rows)
    integrity = []
    for original, replay in ((live_dir, OUTPUT/"replay_v1"), (offline_dir, OUTPUT/"offline_replay_v3")):
        integrity.append({"original": original.name, "replay": replay.name, **{
            name: (original/name).read_bytes() == (replay/name).read_bytes()
            for name in ("metrics.json", "rows.jsonl")}})
    if not all(item[name] for item in integrity for name in ("metrics.json", "rows.jsonl")):
        raise ValueError("replay changed the result")
    if manifest["source_sha256"] != read_json(offline_dir/"manifest.json")["source_sha256"]:
        raise ValueError("formal E1/E2 source versions differ")
    for relative, expected in manifest["source_sha256"].items():
        if hashlib.sha256((ROOT/relative).read_bytes()).hexdigest() != expected:
            raise ValueError("frozen experiment source changed")
    if manifest["data_sha256"] != digest([c for c in build_cases() if c["split"] == "test"]):
        raise ValueError("held-out data changed")
    changed = {"faults": faults, "replay_byte_identical": integrity,
               "all_cases_sha256": digest(build_cases()),
               "formal_sources_match": True, "held_out_data_unchanged": True}
    dump(OUTPUT/"audit_summary.json", changed)
    with (OUTPUT/"fault_detection.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=["fault", *next(iter(faults.values())).keys()])
        writer.writeheader()
        writer.writerows({"fault": fault, **result} for fault, result in faults.items())
    with (OUTPUT/"risk_coverage.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["experiment", "method", "coverage_requested", "required", "reachable", "errors", "risk"])
        for name, data in (("E1", offline), ("E2", live)):
            for method, result in data["methods"].items():
                writer.writerows([name, method, p["requested_coverage"], p["required"], p["reachable"],
                                  p["errors"], p["risk"]] for p in result["risk_coverage"])
    plot_metrics(offline, live)
    fault_table = ["| 注入类型 | 实际修改目标 | P1拒绝 | P1放行 | 放行中的文本错误 | 放行中的来源错误 |",
                   "|---|---:|---:|---:|---:|---:|"]
    for fault, result in faults.items():
        fault_table.append(f"| {FAULTS[fault]} | " + " | ".join(str(v) for v in result.values()) + " |")
    issues = [r for r in live_rows if r["method"] == "P1_binding_guard" and r["accepted"] and not r["correct"]]
    dump(OUTPUT/"model_error_examples.json", issues)
    times = [r["elapsed_seconds"] for r in live_calls]
    total_tokens = {name: live[name]+preflight[name] for name in ("input_tokens", "output_tokens")}
    lines = [
        "# 分层识别与证据校验：原文绑定子机制实验报告", "",
        "本轮已完成受控故障注入和真实模型文本试验。故障注入验证了部分引用合同缺陷可被拒绝，"
        "正式模型试验未观察到后处理校验的增益。实验不覆盖图像转录、全局题号分配或局部重识别闭环，"
        "不能据此宣称完整方法提高真实答卷准确率或具备专利创造性。", "",
        "## Material Passport", "",
        "- Origin Skill: patent-skills / research-planning / experiment-agent",
        "- Origin Mode: plan → isolated prototype → run → replay → audit",
        "- Origin Date: 2026-10-19（Asia/Shanghai）",
        "- Verification Status: EXECUTED_AND_REPLAY_VERIFIED（仅限人工文本受控条件）",
        "- Version Label: answer_evidence_pilot_v1；正式E1=offline_v3，正式E2=live_v1", "",
        "## 1. 冻结设计与实施范围", "",
        "方案在读取任何模型结果前冻结，见[PROTOCOL.md](../../experiments/answer_evidence/PROTOCOL.md)。"
        "比较六组：当前结构化提示B0、同输出加0.65置信阈值B1、原文绑定提示P0、同输出加可执行校验P1，"
        "以及移除文本校验A1、移除来源校验A2。P0和P1共享同一模型响应，才用于隔离校验贡献。"
        "B0是当前生产结构化提示的输入适配，不是生产端到端流水线。", "",
        "人工数据共40场景、20家庭、80个预登记题目/子题目标；按家庭划分16 dev场景和24 test场景。"
        "正式E1/E2均仅使用test的12家庭、24场景、48目标，其中42个有确定作答、4个unseen、2个unclear。"
        "dev仅用1场景做2次连通性检查。公开输入只含题目和带来源标识的转录块，gold不进入提示或校验器。"
        "同文不同来源、跨页续答、子题、教师批注、含糊与空白等均有覆盖；channel是已知受控字段，不是图像分离结果。", "",
        "原型只检查合法题号域、answered状态、非空文本、有限置信度、学生来源、连续摘录、答案与拼接摘录相等。"
        "仅归一化空白和一层外部数学定界符，保留符号、单位、大小写及标点；不执行公式或判断数学对错。"
        "主正确性由独立gold的题号、状态和原答文本判定，来源ID准确性单列辅助指标。", "",
        "主要终点预先固定为50%覆盖率的P1−P0放行文本错误风险；缺失、重复、失败不移出分母。"
        "辅助覆盖点25%、75%、100%；不可达记null。按family进行500次配对bootstrap，seed1729。"
        "这只是小样本经验描述，不作总体显著性结论。", "",
        "## 2. E2：正式模型试验结果", "",
        method_table(live), "",
        "所有方法都对6个unseen/unclear目标弃权，其余42个目标放行。没有服务/解析失败、缺失/重复目标或额外目标。"
        "B1没有额外剔除作答；P1和两个消融组的放行决定与P0完全相同。"
        "来源引用组未出现来源ID集合不匹配；B0/B1未要求引用，其来源准确性不能从计数0推断。", "",
        "主要结果：P0与P1在50%覆盖率均为1/24=4.17%，风险差0个百分点；"
        "12家庭配对bootstrap有效500/500，经验区间[0,0]，discordant families=0。"
        "由于两组共享输出且没有任何额外拒绝，这个区间只反映本批判断完全相同，不表示总体风险差精确为零。"
        "当前提示B0在本轮为0/42文本错误，因此本轮没有证据支持绑定方案优于当前提示。", "",
        "唯一的严格原文不一致发生于f20_v1 / Q1(1)：gold为`3x=9，x=3。`，"
        "绑定输出为`3x=9 x=3`，引用分别为`3x=9`和`x=3`。模型省略了逗号和句号，"
        "但答案与其自行选取的摘录拼接后相等，校验器因此放行。数值、等式和来源没有变化；"
        "这是严格转录保真的标点遗漏，不能称作数学评分错误或虚构推理。"
        "它暴露了“摘录存在且相等”不能保证摘录覆盖完整原答。逐项见[model_error_examples.json](model_error_examples.json)。", "",
        "100%覆盖点对所有方法均不可达；不能把拒绝6个不明确目标当作100%自动处理。", "",
        "## 3. E1：故障注入与反例", "",
        f"正式E1在24个test场景上构造{len(offline_calls)}个清洁/故障变体，共462个目标实例。"
        "这些是同一48目标的反复变体，不是462份独立答卷。所有方法观察相同的人工候选，不请求模型。"
        "下表仅统计每种故障实际修改的目标，排除同场景未修改的伴随目标；"
        "缺失引用等属于引用合同缺陷，即使答案文本正确也可被拒绝，不能都计为答案错误。", "",
        "\n".join(fault_table), "",
        "清洁组：42/42个确定作答放行，误拒0；其余6个不明确目标弃权。"
        "七类预设引用/文本缺陷合计168/168个修改目标被拒绝，只能解释为该受控故障集合下的检出能力。", "",
        "两个预登记反例全部逃逸：36/36个错误题目归属仍可通过，其中4个同文错绑在主文本指标中也被判正确，"
        "但来源指标明确判错；21/21个上游转录已错的候选被忠实引用并放行。"
        "上游错录是人为同步修改公开块与候选、保留独立gold来模拟，不是实际图片识别结果。", "",
        method_table(offline), "",
        "E1在50%覆盖率的P0文本风险为80/231=34.63%，P1为49/231=21.21%，差−13.42个百分点。"
        "该差值依赖人为故障配比及固定哈希平局排序，不是自然模型错误率改善。"
        "500次family重采样中332次双方可达、168次不可达；仅可达样本的条件经验区间约"
        "[−16.67,−7.76]个百分点。这个条件区间不支持总体推断，也不能替代E2主要结果的零增益。", "",
        "## 4. 调用、耗时与重放", "",
        f"正式模型：`{manifest['model']}`，配置名`{manifest['profile']}`。温度0，thinking关闭，"
        "输出上限1200 tokens，单次超时45秒、runtime和SDK重试0、并发3；两种提示按固定seed随机交错。"
        "全局900秒是停止新调度的阈值，在途请求可能超出该阈值，本轮没有触发。", "",
        f"正式48/48调用成功，实际invoke48次、JSON兼容回退0；调度运行耗时{progress['elapsed_seconds']:.2f}秒，"
        f"单请求中位数{statistics.median(times):.2f}秒、最大{max(times):.2f}秒。"
        f"正式用量input={live['input_tokens']}、output={live['output_tokens']} tokens，48/48响应报告用量。"
        f"加上dev预检，本任务共50次实际invoke，input={total_tokens['input_tokens']}、"
        f"output={total_tokens['output_tokens']} tokens；未换算无依据的货币费用。", "",
        "E1与E2各完成一次离线重放，metrics.json和rows.jsonl分别逐字节一致；重放新增模型请求为0。"
        "这验证保存响应的计算可复现，不表示再次联网采样能得到相同回答。"
        "校验器、样本、指标和队列控制共108项focused测试通过。Windows默认pytest临时目录出现权限错误，"
        "改用本实验输出下的新basetemp后全部通过；未修改系统权限。", "",
        "## 5. 实现检查与版本记录", "",
        "offline_v1存在清洁跨片段候选引用包含题号标签的生成器错误，造成4个误拒；该运行保留，不用于最终结论。"
        "offline_v2修正为从各块提取能够顺序拼接gold的连续摘录，此oracle逻辑只用于E1造样，绝不进入模型或校验。"
        "正式采样前另修异常block_id类型导致分析崩溃、原始主点不可达仍输出条件区间、失败熔断未锁存三处执行问题。"
        "offline_v3与live_v1源码哈希一致；数据、模型提示、校验合同及主要终点未因模型结果调整。"
        "正式结果后仅增加测试、说明与本报告生成脚本，没有修改冻结实验源码或增加模型请求。", "",
        "## 6. 能支持的结论及下一轮设计", "",
        "本轮支持：原文引用合同可以通过程序执行，能拒绝预设的符号改写、无依据增补及来源伪造；"
        "本轮不支持：提高真实手写识别准确率、降低真实场景错误放行率、实现完整题号归属保障或证明专利创造性。"
        "教师标注在数据中已经分好channel，未验证笔迹分离；只有12个test家庭、一个模型、一次重复，"
        "人工文本样本可能过易；阈值与置信度未经校准。主指标对标点也严格敏感，应另报数值/符号错误，"
        "但不能在本次结果产生后替换主要终点。", "",
        "下一轮应围绕这次暴露的缺口预登记：不可变原图区域及字符区间、连续摘录覆盖完整性、"
        "题号/子题/跨页归属约束、校验失败后有次数上限的局部重识别。"
        "先建立经独立人工校对的图像—转录—题号/子题—原图区域真值，再运行端到端盲转录与局部恢复对照。"
        "需要同时保留不做恢复组、全页重识别组、仅置信阈值组，并固定共同覆盖率、重试上限和调用成本。"
        "该下一轮尚未执行，不应写成已经具备的实现或实验效果。", "",
        "建议真实数据采集目标：至少100份答卷、不同试卷版式及笔迹，双人独立标注后裁决；按学生和试卷模板隔离开发/测试。"
        "这是采集建议，不是已经完成的统计功效计算；最终样本量应按独立先导数据的错误率与可检出差异确定。"
        "覆盖错行/跨页、同文异题、修改痕迹、遮挡、教师批注、缺页、空白与模糊；未授权或无真值的历史产物不能直接作测评集。", "",
        "## 7. 交付与可复查证据", "",
        "- [方案](../../experiments/answer_evidence/PROTOCOL.md)与[运行说明](../../experiments/answer_evidence/README.md)。",
        "- [正式模型指标](live_v1/metrics.json)、[逐目标判断](live_v1/rows.jsonl)、[原始提示与响应](live_v1/calls.jsonl)。",
        "- [正式故障指标](offline_v3/metrics.json)、[实际修改目标检出表](fault_detection.csv)、[固定覆盖率表](risk_coverage.csv)。",
        "- [数据及重放核验](audit_summary.json)、[模型与源码哈希](live_v1/manifest.json)。",
        "- [风险覆盖图](risk_coverage.png)及[SVG矢量图](risk_coverage.svg)。", "",
        f"完整人工数据SHA256：`{digest(build_cases())}`。",
        f"正式test数据SHA256：`{manifest['data_sha256']}`。",
        "哈希验证通过：正式数据没有改变，正式E1/E2冻结源码一致，当前冻结源码与运行时记录一致。", "",
        "本轮只新增experiments/answer_evidence及tests/experiments研究文件，结果写outputs/answer_evidence_experiment；"
        "未修改生产提示、API、数据库、评分或学情链路，也未读取/外传真实学生内容。", "",
        DISCLAIMER, "",
        "【服务调用记录】本轮代码定位使用本地CodeGraph；研究执行复用项目现有LangChain runtime，"
        "仅将人工构造public文本发往配置模型，预检2次＋正式48次均成功；重放与作图没有外部请求。"
        "未查询学生信息、未调用消息发送工具。", "",
    ]
    (OUTPUT/"实验报告.md").write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps({"report": str(OUTPUT/"实验报告.md"), "formal_live_calls": len(live_calls),
                      "offline_variants": len(offline_calls), "replay_verified": True}, ensure_ascii=True))


if __name__ == "__main__":
    main()
