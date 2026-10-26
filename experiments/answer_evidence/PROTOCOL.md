# 答卷原文证据绑定实验方案 v1

## Material Passport

- Origin Skill: research-planning / experiment-agent
- Origin Mode: plan → run
- Origin Date: 2026-10-19
- Verification Status: UNVERIFIED（执行结果另存）
- Version Label: answer_evidence_pilot_v1

## 研究问题、边界与假设

研究问题：在同一结构化输入上，引用原文块与原文摘录、并进行可执行保真校验，是否减少无依据改写及错误结构化结果放行？

这是人工构造文本片段的机制实验与真实模型小规模试验，不是学生手写图像/OCR端到端评测，也不证明专利新颖性或创造性。当前工作区有裁剪图和历史模型产物，但没有确认它们具备独立人工校对的转录与归属真值；本轮不读取或外传真实学生作答内容。

H1：原文绑定校验可检测部分数字、正负号、指数、单位等改写。H2：真实模型中该机制是否改善错误放行尚未知；可能因指针格式错误而降低覆盖率。H3：合法但错误的归属、首层转录已错等情况可能无法被本机制检出，必须保留反例。

## 冻结数据与接口

`build_cases()` 返回40个人工构造场景，来自20个语义家庭，每个家庭2个变体；8个家庭为dev（16场景），其余12个为test（24场景）。家庭不跨split。正式模型实验仅运行test，一次重复；dev用于连通性与实现检查。数据在读取模型结果前固定，生成后记录SHA256。

每个case结构：

```json
{
  "case_id": "...", "family_id": "...", "split": "dev|test", "category": "...",
  "public": {
    "questions": [{"question_id":"Q1", "question_type":"fill", "problem_text":"...", "sub_questions":[]}],
    "blocks": [{"block_id":"b1", "page_index":0, "channel":"student|teacher", "text":"..."}]
  },
  "gold": [{"question_id":"Q1", "sub_question_id":null, "status":"answered|unclear|unseen", "student_answer_text":"...", "source_ids":["b1"]}]
}
```

模型只看到`public`，不传gold、split、family/category、故障类型或预期判断。channel是受控输入条件，不代表本轮解决了图片笔迹分离。gold由构造数据时确定，不由模型输出或校验器生成。

绑定方法的模型答案除现有题号、状态、原答文本、置信度外增加：

```json
{"evidence":[{"block_id":"b1", "quote":"原始块内连续摘录"}]}
```

## 处理组与消融

- B0/current_prompt：复用`PromptStore.answer_struct_and_align_prompt`，同一模型调用后只检查基本结构与题目域；这是当前结构化提示的适配基线，不等同整个生产流水线。
- B1/confidence：复用B0同一输出，增加预设置信度阈值0.65；不增加调用。
- P0/binding_prompt_only：相同public输入、相同模型，增加来源引用输出和保持原答要求；只做基本结构检查。
- P1/binding_guard：复用P0输出，增加原文引用校验。
- A1/no_text_check：P1移除答案与摘录一致性检查。
- A2/no_source_check：P1移除来源引用检查。

比较B0和P0可观察提示与输出格式的变化，比较P0和P1才隔离后处理校验的贡献。移除检查的组不得凭空获得额外gold信息。

## 校验器接口与明确限制

`validate_answer(answer, public_case, *, require_binding=True, preserve_text=True, check_source=True) -> {accepted: bool, reasons: list[str]}`。

只接收public，禁止接收或读取gold。基本条件：题号/子题号在公开题目域，状态为answered，文本非空，置信度若存在须为有限0—1数值；缺失置信度允许但排序计为0。未知、含糊、不见答案均作弃权，不自动记零。

开启来源检查时：evidence非空；块存在、channel为student、quote为原块内非空连续摘录。开启保真检查时：作答与按顺序拼接的引用摘录，经保守格式归一化后一致。归一化仅去首尾数学定界符和空白，保留正负号、指数、括号、大小写、单位、分隔和语法；不执行表达式、不做一般代数化简。

这不能证明图像转录正确，也不能仅凭摘录存在证明题号绑定正确。错误绑定但文本可引用、上游OCR已错误且下游忠实引用，均须作为可能逃逸的反例。不得在实验后暗中加入按gold题号拦截的规则。

## 两种执行

E1故障注入：在公开的人工构造场景上构造清洁候选及受控故障，所有处理组观察相同候选。测各类检出/逃逸与误拒；故障发生率由实验人为设定，禁止称作真实模型错误率。必须含错误归属、上游已错等负对照，不允许仅包含必被校验器识别的故障。

E2真实模型：24个held-out场景×2种提示×1次，共48次逻辑调用；先做最多2次dev连通性调用，整个任务初始预算最多50次。每次输出token上限1200，temperature按现有runtime固定0，关闭thinking，超时45秒、外层重试0、并发3。底层JSON兼容回退的额外模型调用须计量，不宣称与逻辑调用完全相等。全局超时15分钟；连续4次服务失败停止新调用并报告剩余未执行场景。不得因结果不好扩大样本或改提示后覆盖原运行。

使用项目`llm_config.json`的`openai_text_gemini_3_flash`及现有配置加载器、LangChain runtime。模型名字从profile读取，不以profile名称推断。不输出密钥，不保存含凭据配置，不修改配置或生产提示。若服务不可用，保留实际错误类别，仍完成E1并明确E2受限，不编造结果。

## 指标与统计

统计单位为预先登记的题目/子题目标，缺失输出和服务失败记未放行，并单列失败率；额外/重复答案单列，不能静默忽略。

- coverage = 放行目标数 / 全部目标数。
- accepted_error_rate = 错误且放行目标数 / 放行目标数；没有放行时为null，不得报告为0%错误。
- wrong_release_per_target = 错误且放行目标数 / 全部目标数。
- correct_release_per_target = 正确且放行目标数 / 全部目标数。
- 另报原文保真错误、题号/子题错误、弃权和解析/服务失败。
- 主要比较点固定为50%覆盖率，辅助网格为25%、50%、75%、100%；取目标数向上取整。置信度排序，相同值按目标ID的固定哈希打破平局，不使用gold挑选。覆盖率不足的点标为不可达，不外推、不临时降低主要比较点。
- 以family为簇做固定seed1729的配对bootstrap，报告区间；仅12个test家庭，区间为探索性描述，不据此宣称总体显著或因果已证实。
- 对模型结果不调参；不以多种指标里最好的一个作为预先成功标准。主要比较为P1与P0在共同覆盖率下的错误放行风险；辅助比较当前提示及置信门控。
- 记录耗时、模型调用数和可得token用量；不在无价格依据时换算货币成本。

执行补充约定（在任何模型结果产生前冻结）：独立gold判分以题目/子题、状态和保守格式归一化后的原答为主要正确性，来源ID准确性另列辅助指标，避免只对绑定组提高主指标要求。重复目标全部视为未放行，额外目标单列；不得按gold挑选候选。模型调用按固定seed随机化case及提示顺序。bootstrap为500次family配对抽样，记录有效与不可达次数；零错误的经验区间不代表总体零风险。保留实际发送的提示、原始模型响应和逐目标判断。

## 工程任务与验收

1. 冻结本协议和接口；记录人工数据/协议/代码哈希。验收：每个family只属一个split，public无gold。
2. 并行实现`cases.py`与`guard.py`，先运行行为测试再扩展。验收：正常引用可放行、符号变化/不存在来源/教师来源可拒绝，合法错误绑定等限制可重现。
3. 实现`run.py`：加载模型、生成故障、记录逐条原始输出、计算指标、执行两类实验。验收：可离线重放、错误不伪装为成功，计量可审计。
4. 运行focused tests、离线E1、dev连通性和held-out E2；重放结果只重新计算，不再次请求模型。
5. 独立审查是否有gold泄漏、拒判分母错误、不可达覆盖率、训练/测试家庭混用或从合成数据外推真实答卷。输出中文结果报告。

源码责任：父agent负责本协议、`run.py`、整合与结果；数据agent只负责`cases.py`及其测试；校验agent只负责`guard.py`及其测试。文件统一UTF-8无BOM，新增文件限`experiments/answer_evidence/`与`tests/experiments/`；结果只写`outputs/answer_evidence_experiment/`。复用现有组件，禁止触碰生产库、业务模块、既有工作区改动和密钥文件。

## 命令与监测

```powershell
python -m pytest tests/experiments -q -p no:cacheprovider
python -m experiments.answer_evidence.run --mode offline --output outputs/answer_evidence_experiment/offline_v1
python -m experiments.answer_evidence.run --mode live --split dev --limit 1 --max-calls 2 --output outputs/answer_evidence_experiment/preflight_v1
python -m experiments.answer_evidence.run --mode live --split test --max-calls 48 --output outputs/answer_evidence_experiment/live_v1
python -m experiments.answer_evidence.run --mode replay --input outputs/answer_evidence_experiment/live_v1 --output outputs/answer_evidence_experiment/replay_v1
```

监测输出目录的JSONL进度与进程存活，保持每分钟以内进展反馈。原始响应均为人工构造材料；没有学生身份数据。报告区分“故障注入”“实际模型输出”“待完成的真实图像研究”，结果可为零收益或负收益。
