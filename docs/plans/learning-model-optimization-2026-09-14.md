# 学情建模算法优化方案

日期：2026-09-14

状态：用户已追加授权实施；确定性修复、版本与影子迁移工具、前端兼容及离线评估基线已实现，验证见 [实施记录](../testing/learning-model-implementation.md)。未迁移真实学生数据，真实效果实验及生产试点仍按独立门槛验收。

范围：评分证据 → 已审核学情汇总 → 独立 Mastery 时序更新 → 离线评测。

方案拆为 **23 个可独立验收的小任务**，具体依赖和文件见第 7 节：

| 工作线 | 主要交付 | 核心验收 |
| --- | --- | --- |
| 评分证据 | 保守数学比较、逐题来源、绑定版本的审核、待审状态与错因 | 数学结构不被破坏，生成候选不冒充人工确认，缺失不算错 |
| 页面学情 | 考试级知识点聚合、不可变审核修订、时间轴与证据展示 | 无关报告/题序/分页不改变同一学情结论，未知不显示成确定百分比 |
| Mastery | 事件修订账本、幂等/乱序重放、按时刻与版本查询 | 重发不增样本，修订可回放，读取不重复衰减 |
| 效果与切换 | 独立校准标签、冻结评测、影子重算、试点与回退 | 先过确定性门槛，再凭独立测试集证实模型改进 |

## 1. 目标、现状与交付边界

首要目标是让教师看到可追溯、不会因输入格式或导入顺序变化而失真的学情结论；预测后续作答作为独立效果指标，不把预测正确率等同于真实知识掌握程度。

当前两条链路继续独立：

- 主页面：`StudentStateService` / `StudentTimelineService` 读取主库最新 approved 报告，生成 `student_state_snapshots`。
- 独立引擎：`MasteryService` 调用 `mastery_engine.py`，数据存储在 `mastery.db`；当前更新为加权移动平均与指数遗忘。`11_ingest_mastery_events` 不会自动入库，本方案第一阶段不增加自动双写。

两条链路复用纯数据校验与证据语义，不共享存储事务，也不把两套数值混合成一个掌握度。沿用 `owner_user_id/student_pk`、AppContext、SQLite 和现有 Worker。

交付分为：

1. **A：确定性与证据正确性。** 修评分、聚合、事件幂等、时间轴、展示和历史重算；可用合成数据完整验收。
2. **B：模型效果提升。** 用经授权的审核数据建立基线，比较难度与时间特征、校准和个性化方案。数据不足时保留已验证的 A 版本，不以完成实验代码代替效果验收。

不纳入：全量替换 DemoService、深度模型直接上线、知识图谱能力自动传播、外部队列、自动修改已审核分数，以及猜测历史身份或真实作答次数。

关联已有边界：[系统优化实施记录](../testing/system-optimization-baseline.md)、[Mastery 身份隔离 ADR](../adr/0007-mastery-owner-isolation.md)、[任务一致性 ADR](../adr/0008-atomic-jobs-and-project-state.md)、[历史作用域迁移流程](../operations/mastery-scope-migration.md)。旧 skill/ADR 中关于裸学号、独立 HTTP 和仓储文件布局的描述，以当前源码为准。

## 2. 已确认问题与验收基线

以下是源码检查和内存/临时库合成复现，不是生产准确率测量。

| 编号 | 当前行为 | 必须达到的行为 |
| --- | --- | --- |
| F01 | 数学清洗删除括号，`(x+1)^2` 与 `x+1^2` 可被认成相同 | 保留数学结构；不能因格式清洗把该案例判为等价 |
| F02 | 上传提取与生成补全合并后整体标记 uploaded | 每题/小题保留真实来源和审核状态，生成补全不能冒用上传来源 |
| F03 | 规则画像可把已有 concept 错因因“两步解题”改成 calculation | 有依据的结构化诊断优先；排版、OCR 可读性不能直接充当认知错因 |
| F04 | profile A=0.9、trace B=0 时只统计 A，弱项数为 0 | B 的有效证据进入汇总；A 的估计与实测证据有明确区别 |
| F05 | profile 每卷一条、trace 每题一条混作同单位，单卷题序可翻转趋势 | 聚合单位、题数、考试数分开；题序不改变跨考试趋势 |
| F06 | 给 K 的两次观测 0→1 前补 9 份不含 K 的报告，K 从 0.6667 变成 0.5238 | 无关报告不改变 K 的值、趋势或证据数 |
| F07 | 缺评分按 0；同一正确事件重发五次由首次 0.625 升至 0.881348 | 未观测不算错；重发零重复更新，真正再次作答独立计入 |
| F08 | 跨批次迟到数据可倒退 last_update；只在本批排序 | 相同事件集合、修订版本和模型参数得到同一结果 |
| F09 | 5 条样本的 confidence=1；Mastery uncertainty=1-最后一次模型 confidence | 样本充分度、预测校准、估计不确定性分别表达；未知不确定性不写 0 |
| F10 | 固定遗忘率 0.008/天，查询却直接返回最后存储值 | 区分测量时刻值和指定 as_of 的估计；参数是否改进由独立评测决定 |

额外纳入时间轴契约：目前先截取 `limit` 份报告再计算累计状态。新版本先确定完整历史状态，再裁剪展示点，改变分页大小不能改变同一节点的数值。

## 3. 证据契约与评分决策

### 3.1 统一纯数据结构

新增小型纯模块 `backend/domain/learning_evidence.py`（计划新建），只包含类型、枚举和校验；不访问数据库、模型或文件。应用层适配 legacy JSON 与两个存储入口。

| 字段 | 规则 |
| --- | --- |
| owner_user_id / student_pk | 由授权服务解析；不得信任上传文件中的身份 |
| assessment_id / attempt_id / question_id / sub_question_id | 区分考试、真实作答及题目；同题重做具有不同 attempt_id，任务重试不是新作答 |
| observation_id / revision | 表示同一次作答观测及后续评分修订；Mastery 对应 event_id/revision；主库报告适配不自动发送 Mastery |
| observed_at / time_source | 事件发生时间和来源，不能用审核时间冒充考试时间 |
| reviewed_at / review_id / review_scope | 审核发生时间与依据；审批整份报告、确认参考答案、修改分数分别记录 |
| grading_status | `graded / missing / ungradable`；独立于已有答卷识别 status |
| score / max_score / score_ratio | 有效分数要求有限数、max_score>0、0≤score≤max_score；仅 graded 产生有效观测；明确布尔正误可适配二元观测 |
| reference_source / reference_review_status / reference_content_hash | 按题/小题保存 uploaded、generated、generated_fallback、missing 或 legacy_unknown，以及审核信息 |
| skill_evidence | 知识点 ID、评分点/步骤依据、贡献权重及映射版本；沿用已有 skill alias，不按中文名称随意合并不同知识点 |
| provenance / model_version | 记录原始结果、生成器/规则版本和规范化版本；模型自报 confidence 保留为原始信息，不直接当作真实可靠概率 |

原始候选分数可存入 provenance。missing/ungradable 不输出可消费的 score_ratio；既有候选分数也必须因状态门控而被排除。明确评分的空白答题可以是 0，OCR 未识别到答案不能自动等同于空白答题。

### 3.2 数学答案比较

第一阶段不增加通用 CAS 依赖：提取 `demo/math_answer_comparison.py`（计划新建），仅支持明确白名单的语法保持型规范化和数值比较；返回 `equivalent / different / unknown`。对数学表达式无法证明等价时返回 unknown，不自动推翻原评分或教师结论。

- 不删除括号、上下标分组、分式/根式结构、单位或定义域条件；不使用 eval、任意代码解析或不受限 simplify。
- 有效精确匹配只能作为证据。教师明确评分优先，教师结论与参考答案冲突应记录冲突，不能静默覆盖。
- 涉及代数解析的后续扩展，必须限制语法、变量域、节点数与耗时；数值抽样通过不能证明全域等价。
- 布尔正确、部分得分和教师评分分别保留；不得为了布尔一致而把部分得分粗暴改为 0 或满分。

### 3.3 逐题参考来源与错因

`paper_reference_answers` 当前只以 `(project_id, question_id)` 唯一。要可靠保存同题多个小题，先用既有迁移系统改为 `(project_id, question_id, sub_question_id)`，父题用空字符串；保留原行 ID/raw，核对外键和兄弟小题，不能只改 raw 后仍被旧唯一键覆盖。

确定的评分顺序：教师明确确认的该题评分 → 经审核的该题参考答案与评分规则 → 自动评分候选。“教师明确确认”指平台人工裁决及审核记录；OCR 识别出的教师批改只是候选信号。生成/混合答案与教师结论冲突、参考答案无法确定或评分所需材料缺失时，自动候选转为待审。整体 uploaded/paper_project 标签只用于概览，不能决定逐题可信度。

审核绑定该题/小题的 content_hash 与参考版本；修改内容使旧审核失效。参考审核更新与项目状态迁移同事务；审查页面显示逐条来源、冲突及失效状态。送入 LLM 的 compact/profile payload 同样保留 grading_status、逐题来源、审核与冲突字段，不能在输入压缩时再次丢失。

规则画像优先汇总已核验的 `error_analysis`，缺乏依据返回 unknown。OCR 可读性属于识别质量；步骤数量属于展示结构；二者均不能单独证明阅读、概念或计算能力不足。LLM 总结提供解释和建议，不增加一次新的独立作答样本。

## 4. 主页面学情聚合 v3

### 4.1 明确输出语义

第一阶段 `value` 表示**已审核证据的知识点表现指数**，不称为“答对概率”或统计置信度。`value_kind` 至少区分 `observed_score / profile_estimate`。

按同一学生、同一项目最新 approved 的契约选择报告，再按知识点处理：

1. 有有效、已审核的逐题/评分点观测时，用这些观测；同知识点的 LLM profile 仅用于解释，不重复加样本。
2. 只在 profile 存在的知识点保留 `profile_estimate`，标明估计来源；它不与 observed_score 混算，不进入确定弱项/强项数量。
3. 所有观测缺失时，返回未知/无数据状态；不得创建 0 分知识点。保留原始 profile 展示和被排除原因，避免静默丢掉历史报告。

这是明确的 v3 语义变更：旧 profile 均值与新得分指数不能直接计算“进步多少”。同知识点跨来源比较时标记 `not_comparable`。

### 4.2 考试内与考试间权重

对考试 e、知识点 k，先计算一个考试级观测：

`z[e,k] = sum(a[i,k] * score[i]) / sum(a[i,k] * max_score[i])`

其中 i 是合格评分点；有明确知识点分值分配时使用该分配，无分配但有多标签时暂用等权且 `sum_k a[i,k]=1`，标记 `coarse_attribution=true`。不能宣称等权解决了多知识点错误归因；引入步骤级贡献属于 B 阶段。

考试间：

`value[k] = sum(w[e,k] * z[e,k]) / sum(w[e,k])`

`w[e,k] = exp(-ln(2) * (as_of - observed_at[e]) / H[k])`

- A 阶段默认 `H=∞`，即每份考试每知识点等权；不再使用全局报告序号，不根据最后一次模型自报 confidence 调权。
- B 阶段在训练/验证数据上选择有限半衰期，与等权基线比较；测试集不能参与参数选择。
- `question_count`、`assessment_count` 分开；同题拆成多个展示节点不增加独立作答数。父题总分与小题分数不能双计。
- 未知 max_score 不假造为 1；显式二元观测单独标明 binary。二元观测和有分值的评分点先在同一明确量尺下适配，不因缺失分值改变其他题权重。

### 4.3 时间、趋势与覆盖率

新数据采集发生时间；过渡优先级为可信 assessment_time → submission_time → 原 job created_at → unknown。每次回退都返回 time_source；不存在已知时间时不显示“学习进步”。reviewed_at 只控制审核记录的新旧选择和知识可见时间。

趋势比较最近两次**不同考试**中同知识点、同 value_kind 的值，第一阶段沿用 ±0.05 展示阈值但标为政策规则、不是统计显著性。只有一次考试或时间不可比较时为 `insufficient_evidence`，不能用题内顺序推断趋势。素养维度没有可靠跨考试同量尺证据时同样返回不足，不从知识点分数自动推导。

新增元数据：`question_count`、`assessment_count`、`effective_assessment_count`、`last_observed_at`、`staleness_days`、`value_kind`、`uncertainty`、`uncertainty_reason`、`source_version`、`model_config_hash`、`data_version`。

`effective_assessment_count=(sum w)^2/sum(w^2)` 仅是权重等效数量，不是“独立样本已证实”，也不是准确率。A 阶段 `uncertainty=null, uncertainty_reason=not_calibrated`；旧 confidence 字段逐步废弃，新前端不展示未经校准的百分比。

overall_mastery 只汇总 observed_score 知识点并返回覆盖数；没有有效观测则状态 unknown。知识点覆盖发生变化时，整体数值变化不能标为整体进步；趋势对齐共同知识点并返回比较覆盖率。弱项/强项仍沿用 0.6/0.8 的提示阈值，明确其政策性质，显示对应考试数，不宣称统计确证。

### 4.4 快照、时间轴与接口兼容

- 版本升级为 `student_state_v3`，独立 timeline 也升级版本。模型参数与算法版本共同参与缓存失效；相同参数不能靠源代码修改而沿用旧 source_version。
- 主库新增不可变 `approved_report_revisions`：保存 owner/student_pk/project_id、approval_revision、job_id、recorded_at、observed_at/time_source、规范化证据正文、reference_versions、payload_hash 与审核依据；同一项目学生的修订用 expected_revision CAS。批准记录和兼容的当前 review 指针同事务发布。hash 用于校验，证据正文用于恢复，不能只保存 hash。
- 当前页面仍取每项目最新 approved 修订；历史评测取 prediction_time 当时已知修订。旧库没有修订正文时仅导入一个标记 legacy_current 的当前快照，不伪造旧版本；无法恢复历史特征的样本退出回测，可转入前瞻验证。
- 快照记录完整来源报告/修订 hash。生成快照前读取来源版本，发布前再次检查，避免旧重算覆盖新审核。
- timeline 对完整所需历史做一次顺序累计、按需保留展示节点，再截取最后 limit 个点；避免对每个节点从头重算全量历史。末节点与相同 data_version/as_of 的快照一致。历史节点默认表示“按当前已审核修订重述的历史”，明确其性质，不冒充当时所知。
- `as_of` 显式注入，测试不依赖真实时钟；不在每次 GET 中写入一次遗忘状态。对过去 as_of 的预测评测使用当时可见修订截止，不能泄漏后来修订的分数。
- v3 的 confidence/uncertainty 可为 null；没有 observed 证据时 overall_mastery 可为 null，相应 delta 也可为 null。先部署同时容忍旧数值和新 nullable 字段、未知状态的前端，再启用 v3 响应；保留 v2 只读快照与影子重建用于对比，生产回退优先选择通过证据不变量的 B1。新页“证据不足”不能被渲染成 0% 或 100% 置信，空时间轴不能画成低分柱。

## 5. 独立 Mastery 事件账本与时序更新

### 5.1 事件身份和修订

新增不可变 `mastery_event_revisions`（仅在 mastery.db）：

`seq, commit_version, owner_user_id, student_pk, event_id, revision, occurred_at, recorded_at, state(active|void), normalized_payload, payload_hash, hash_version, actor_user_id, revision_reason, origin_*`

同时新增 `mastery_model_configs(algorithm_version, config_hash, config_json)`，保存可重放的参数正文，不能只留不可恢复的 hash。新状态与解释使用 `mastery_skill_state_v2` 和 `mastery_evidence_projection_v2`：分别按作用域/学生/知识点和作用域/事件/修订/知识点存储，并记录 model/config/data_version。旧 student_mastery/evidence_chain 暂保留为 v1 对照；v2 的事务重算只替换 v2 投影，不删除旧证据或旧迁移登记。

唯一键为 `(owner_user_id, student_pk, event_id, revision)`。事件 ID 在一次真实作答创建时确定，不能由每次 HTTP 重试临时随机产生，也不能仅用 problem_id。新客户端在提交前持有并复用 ID；切入事件账本前同步更新 Flask、CLI、temporal 与迁移工具生产者。账本启用后拒绝缺稳定 ID 的普通写入；旧客户端在启用前有升级窗口，不用临时随机 ID 伪装幂等。

- 相同 ID/revision/hash 重发：返回原 receipt 与 duplicate=true，零新增证据、零再次更新。
- 相同 ID/revision、不同 hash：409。
- 评分更正：同 ID，revision 递增并携带 expected_revision；并发修订只有一个成功。
- 同题真实重做：新 ID，即使同分同答案也单独保留。
- 撤销/取消证据：写 void 修订，保留历史，重算时剔除。

建议批次入库返回 `records_received / revisions_inserted / duplicates / student_states_rebuilt / data_version`；按事件给 receipt，重放可区分先前已成功与本次新增。应用路由明确映射参数错误 400、修订冲突 409、资源权限按既有边界返回。

### 5.2 事务与确定性重算

整批身份/分数预检 → Mastery 单库 BEGIN IMMEDIATE → 校验最新修订与 hash → 插入修订 → 为受影响学生选出有效事件 → 重算状态和证据投影 → 提交。

排序固定为 `(occurred_at, event_id)`，不能用到达顺序 seq 作为同时间事件的模型排序；seq 只表示知识版本截止。对同批同事件多修订先按修订序号校验，原子接受或整体拒绝。同一事务新增行共享 commit_version（本次最大 seq），对外 data_version 只接受已提交边界，不能借指定批次中间 seq 读出从未独立提交过的半批状态；读取版本仍受 owner/student 授权约束。

第一版按受影响学生完整重放，避免修改 skill_tags 后残留旧知识点。输入相同、模型/config/data_version 相同，数值与有效证据集合一致；内部浮点计算不逐步 round，仅在持久化/展示边界按固定规则输出。事务内没有模型调用、网络或 PDF；先测量长历史重放的锁时间，超过预算时再引入事务外计算+data_version CAS，不先引入队列或复杂检查点。

主库 mastery_events 仍是镜像审计，Mastery 自身账本保存最小 actor/修订依据。主库镜像失败需明确告知 Mastery 已提交；重发相同 receipt 不重复更新。跨库自动补写属于独立可靠性任务，不能宣称本方案已实现分布式事务。

### 5.3 第一阶段模型与查询

A 阶段保留当前 eta、source_weights、lambda 和初始值作为对照，只修正证据门控与重放。记录 model/config 版本；不同时调参，以便定位数值变化原因。

查询返回 `recorded_mastery`、`last_observed_at`、`as_of_estimate`、`as_of`、`data_version`、`model_version/config_hash`。当前 fixed-decay 估计仍可用原公式，但必须标明估计时刻；API 不再把旧测量值当今天的值。缺少有效观测时返回未估计，不把 initial_mastery=0.5 伪装成已测量结果。

既有 `mastery/last_update` 在兼容窗口作为 recorded_mastery/last_observed_at 的明确别名，不能悄悄改成 as_of 值；as_of 分级单独命名。无证据响应保留可识别状态，新消费者先兼容再切换展示；现有 CLI/API 的响应契约纳入 T10b/T11 回归。

`as_of + data_version` 共同决定复现：先选截止 seq 时可见的最新修订，再按其 occurred_at≤as_of 过滤。未来事件、已撤销事件不得进入结果；新修订改动发生时间时同样重算。查询不会修改状态；重复查询不能重复衰减。

向量、学生报告、考试汇总和 temporal 输出都使用同一选定模型/数据投影；不能只切换单个掌握度接口而让其它入口继续读旧表。查询接受已登记的 config_hash，对不存在的配置明确拒绝，不从 hash 猜回参数。

### 5.4 旧数据处理

- 通过备份/影子库执行，不对原库原地猜测去重。保留 scoped evidence_chain 原行 ID、legacy_evidence_chain 和实际已有 `mastery_migration_rows`。
- 旧 evidence_chain 是一题一知识点一行；每行采用本次备份 hash＋source_table＋row_id 生成稳定 legacy 事件，只使用该行 skill_id/score_ratio，不再次展开 evidence_json.skill_tags。
- 标为 `legacy_skill_row`，数量不能展示为“真实作答次数”。不能凭相同学号、题号、来源或时间自动合并。
- 记录 `origin_backup_id/source_table/old_row_id`。`mastery_migration_rows` 没有到新 scoped evidence_chain.id 的完整映射；无法证明跨轮关联时标记 lineage 未解析，不能删除旧账本或伪造对应关系。
- 无可信身份、分数、时间、修订顺序的历史行生成隔离清单，不能静默填默认值。旧表和备份用于追溯，新投影从新事件账本生成。

## 6. 离线评测与模型升级

### 6.1 数据和切分

评测导出默认只读，显式 owner/学生/时间范围；移除可识别信息和非必要原图、答案正文，导出版本与哈希。生成金标只用教师审核或独立双标数据，不用另一个 LLM 的结论当真值。

至少分别覆盖数学比较、OCR 不确定、参考来源、分数、错因、知识点映射及后续作答。争议标签保留 disputed，评估拒判覆盖率，不强行二分类。

按时间划分训练/验证/测试；同一次作答的所有小题映射、任务重跑和评分修订保持同一分组。适配实际用途分别报告：既有学生未来预测、未见学生泛化、未见题/同卷泄漏受控测试。对历史预测特征限制 available_at≤prediction_time；后来审核的标签可用于结果核验，不能提前进入特征。身份映射、难度、权重和校准器只在训练/验证范围拟合。

主库回测必须依赖已保存的 approved_report_revisions 正文，Mastery 依赖事件账本。仅有当前报告 JSON 或 hash 的历史样本，不能重建“当时可见”事实；导出器明确排除并报告数量，不能通过取当前值补齐来绕过防泄漏。旧历史数据不满足条件时，A 阶段先开始前瞻记录，再累积 B 阶段验证集。

### 6.2 候选模型与输出含义

| 候选 | 内容 | 启用条件 |
| --- | --- | --- |
| B0 | 原聚合与原 EMA，冻结版本 | 仅作可复现基线，不保留已确认错误作生产策略 |
| B1 | A 阶段修正后的考试级聚合、事件重放 | 确定性与业务验收通过即可交付 |
| B2 | 逻辑回归知识追踪：题/知识点难度、历史对错次数、时间间隔、来源；正则化与共享先验 | 有足够有效、可分割的审核观测，验证集选参后再测冻结测试集 |
| B3 | BKT 作为二元观测对照；必要时加入可拟合遗忘项 | 不把当前 EMA 命名为 BKT；使用猜测/失误/学习等明确参数并检查可识别性 |
| B4 | 部分得分回归、分层参数与步骤级知识点贡献 | 与二元预测分开评价；题库稀疏时回退到共享难度，不能硬拟合每题参数 |

**固定预测任务与 B1 适配器：** 二元目标是“下一次独立作答在既定评分规则下是否完全正确”，不把 missing/ungradable 编成负标签。对当前题的已知知识点，用预先冻结的评分点贡献权重合成 B1 历史 observed_score 指数 x；无映射/无有效历史时使用训练集同科目年级的先验，分层数据不足再回退训练集总体先验，并单独报告冷启动结果。使用只在训练集拟合、斜率非负的单变量 logistic 链接 `p_B1=sigmoid(a+b*logit(clip(x,eps,1-eps)))`；eps、题目映射与回退规则写入配置。页面 value 仍是指数，不因评测适配而改称概率。B2 输出相同目标的概率；BKT 使用含 guess/slip 的作答预测概率而非直接用潜在掌握概率。部分得分另用 B1 加权历史得分预测和 MAE 比较，不能混用二元主指标。

二元预测预先指定 log loss 为主指标，Brier/校准与各分层作为门槛，AUC 为辅助；评分链的误判正确率、分数 MAE 和拒判率独立验收。校准器如需验证集拟合，先按时间把验证集划为调参段与校准段，或使用保持时间/学生分组的交叉拟合；冻结测试集只评估一次，不做阈值选择。

部分得分 y=0.6 不能被解释为“0.6 次独立 Bernoulli 成功”后宣称精确 Beta 后验。第一阶段不发布这样的可信区间。预测概率的校准与学生潜在能力的不确定性分别验证；需要参数区间时在独立学生/考试簇上重采样，并明确其估计对象和不足。

**两个校准标签必须分开：** 评分可靠性标签是“冻结的自动评分是否与后续教师判定一致”（部分得分按预先规定的容差比较），不能使用“学生是否答对”作为评分可靠标签；后续作答预测的标签才是学生实际正误。两者各自拥有数据集、模型/校准器版本与评测报告。保存审核前的自动候选，不能用已被教师修正后的分数冒充自动输出。

仅有模型自报 confidence 时优先用上述评分可靠性标签拟合分箱/单调校准；没有 logits 时不直接套用 temperature scaling。来源 exam>practice>homework 和方法正确度乘权都作为待验证假设；错误方法不应仅因“不正确”就降低负面证据权重。新可靠性特征应表示识别/评分证据是否可信，并与学生能力分开。

### 6.3 验收指标与上线门槛

- 评分：误判正确率、分数 MAE、错因宏平均 F1/一致率、拒判率及拒判后的正确率；按题型、参考来源和 OCR 质量分层。
- 后续作答：二元 log loss、Brier、AUC、校准曲线；部分分数 MAE/RMSE；弱项识别与教师标注的一致性。
- A 阶段：F01—F10 与时间轴分页不变性全部通过；同事件重放状态相同；身份隔离与已审核去重回归不退化。行为正确性无需等待训练集。
- B 阶段：冻结测试集上，主指标优于 B1，按学生/考试聚类的配对重采样 95% 区间支持改进；误判正确率不劣于 B1，且主要题型/来源分层无明确退化。样本不足以支持结论时报告未证实，不自动上线。
- 同时记录耗时、成本和重放锁占用：合成 100/1,000/10,000 事件/学生测量 p50/p95。短事务实现的暂定验收预算为 1,000 事件 p95≤250 ms，10,000 事件 p95≤1 s；是待基准确认的工程预算，不是当前性能承诺，超出时先采用版本 CAS 重算方案。

参考依据：[知识追踪模型比较研究](https://theophilegervet.github.io/assets/pdf/gervet2020deep.pdf)表明模型选择依赖数据条件；[预测校准研究](https://proceedings.mlr.press/v70/guo17a.html)支持把概率校准作为独立评测。它们不证明本项目采用某模型一定提高准确率。

## 7. 实施任务与并行安排

以下标注“新”的文件尚未创建；其余为当前路径。每项最多 5 个主要文件，测试/代码/文档均计入；实施发现范围超出时拆子任务，不在同一任务横跨独立子系统。

### T00：冻结契约与反例集（S，无依赖）

- 文件：新 `backend/domain/learning_evidence.py`；新 `tests/modeling/test_evidence_contract.py`；新 `tests/modeling/fixtures/algorithm_counterexamples.json`。
- 验收：身份与评分门控明确；F01—F10 输入/预期及版本固定；旧结果与新语义分别命名，不把旧坏输出当正确断言。
- 验证：契约测试、UTF-8/JSON 校验；生产算法尚未使用新契约。

### T01：数学比较保护（S，依赖 T00）

- 文件：`demo/service.py`；新 `demo/math_answer_comparison.py`；新 `tests/demo/test_math_answer_comparison.py`。
- 验收：括号/指数/分式/根式/单位反例不误判；unknown 不覆盖教师与既有结果；正常选择题/明确等价格式仍可处理。
- 验证：新比较测试及 `test/test_demo_server_json_contract.py` 的相关评分用例。

### T02：参考答案小题身份（M，依赖 T00）

- 文件：`backend/infrastructure/db.py`；`backend/infrastructure/repositories/paper.py`；`backend/application/paper_service.py`；`tests/platform/test_reference_answer_repository.py`；新 `tests/platform/test_reference_answer_subquestion_migration.py`。
- 验收：父题和多个小题互不覆盖；旧数据迁移保留 ID/raw 与关联；重复迁移和回滚演练不丢数据。
- 验证：repository/迁移测试、`test_paper_service_reference_images.py`。

### T03：逐题来源贯通（M，依赖 T02）

- 文件：`demo/service.py`；`backend/application/analysis_service.py`；`backend/application/paper_service.py`；`tests/demo/test_reference_answer_generate_routing.py`；`tests/platform/test_reference_answer_stage.py`。
- 验收：上传缺题→生成补全→DB→重新评分保留题/小题来源和 content_hash；不确定生成答案待审；原有 uploaded/generated/generated_fallback 语义可追溯。
- 验证：routing/stage 测试；与 T01 串行编辑 demo/service.py。

### T03a：参考审核版本校验（M，依赖 T03，与 T04a 串行编辑服务）

- 文件：`backend/api/routers/paper_projects.py`；`backend/application/paper_service.py`；`backend/infrastructure/repositories/paper.py`；新 `tests/platform/test_reference_approval_versions.py`。
- 验收：审核 POST 接收 expected_manifest_hash，事务中校验实际题/小题内容并保存审核；题目/答案变化使旧确认返回 409；审核与 ProjectStateService 状态迁移全部成功或全部回滚。
- 验证：两个独立连接交错修改与确认、整批旧版本确认零写入；旧前端升级窗口结束后启用该必填契约。

### T03b：参考证据审查界面（M，依赖 T03a，可与 T04a 并行但不共同编辑服务文件）

- 文件：`frontend/src/api/projects.ts`；`frontend/src/pages/AnswerReview.tsx`；`backend/application/paper_project_artifacts.py`；新 `frontend/tests/reference-evidence-review.test.mjs`；新 `tests/platform/test_reference_evidence_review_api.py`。
- 验收：父题/兄弟小题来源、审核和冲突可见；内容变化后旧审核失效；批量确认绑定实际展示的内容版本，竞争修改返回冲突。
- 验证：API 与组件行为测试、build，隔离页面执行混合来源确认及修改后重审。

### T04a：评分状态门控（M，依赖 T01/T03/T03a）

- 文件：`demo/service.py`；`backend/application/analysis_service.py`；`backend/application/paper_service.py`；新 `tests/demo/test_grading_evidence_policy.py`；新 `tests/platform/test_grading_evidence_review.py`。
- 验收：missing/ungradable 不输出有效观测；教师评分与自动候选冲突显式保留；graded 部分得分与布尔正确性不会互相错误覆盖。
- 验证：新评分/审核集成测试、既有 score review 测试。

### T04b：诊断输入与错因回退（M，依赖 T04a）

- 文件：`demo/service.py`；`demo/profile_builders.py`；`demo/data_utils.py`；新 `tests/demo/test_error_profile_evidence.py`。
- 验收：compact/profile 输入不丢评分状态、来源与审核；结构化 concept 不被步骤数改成 calculation，OCR 质量不直接改变学生 reading 能力；无证据为 unknown。
- 验证：同一答案改变换行/步骤分段/识别质量的变形测试。

### T04c：共享报告与评分审查适配（M，依赖 T04a，可与 T04b 并行）

- 文件：`frontend/src/components/report/normalizeAnalysisReport.ts`；`frontend/src/components/report/ReportView.tsx`；`frontend/src/pages/ScoreReview.tsx`；`frontend/tests/report-normalizer.test.mjs`；新 `frontend/tests/grading-evidence-review.test.mjs`。
- 验收：normalizer 保留 value_kind/grading_status/来源和冲突；missing/ungradable 的候选不进入确认成绩与统计；待审、人工裁决和 profile 估计在共享报告/评分页一致显示。
- 验证：真实组件与 normalizer 行为测试、build；保留旧报告兼容但标明 legacy_unknown，不能只改外层 StudentProjectReportPage。

### T05：发生时间与报告来源版本（M，依赖 T00）

- 文件：`backend/application/project_command_service.py`；`backend/infrastructure/repositories/analysis.py`；`backend/api/routers/paper_projects.py`；`frontend/src/api/projects.ts`；新 `tests/platform/test_learning_observation_time.py`。
- 验收：可信时间透传与格式校验；旧记录明确 fallback/unknown；审核排序和发生时间排序各用其职，客户端不能注入身份。
- 验证：API/命令测试及前端 build。首版允许可选时间字段并保留服务器 submission_time，不要求先做完整考试日历 UI。

### T05b：主库审核修订正文（M，依赖 T00/T04a/T05）

- 文件：`backend/infrastructure/db.py`；`backend/infrastructure/repositories/analysis.py`；`backend/application/student_state_service.py`；新 `tests/platform/test_approved_report_revisions.py`。
- 验收：批准时原子冻结证据正文/参考版本/来源和时间；更正/重跑增加修订而非覆盖旧证据；旧无版本历史标明不可恢复，不捏造旧 available_at。
- 验证：修订并发 CAS、批准事务失败零新版本、按知识截止恢复旧正文及主库 owner 隔离。

### T06：考试级知识点聚合（M，依赖 T00/T04a/T05）

- 文件：新 `backend/application/learning_aggregation.py`；`backend/application/student_state_service.py`；`tests/platform/test_student_state.py`；新 `tests/modeling/test_learning_aggregation.py`。
- 验收：F04—F06；profile 与 observed 分池、父子题不双计；缺失证据/覆盖变化不会伪造弱项或进步。
- 验证：纯函数排列、重复、无关数据插入及部分得分测试；legacy approved 去重保持不变。

### T07：快照与时间轴一致（M，依赖 T06/T05b）

- 文件：`backend/application/student_state_service.py`；`backend/infrastructure/repositories/student.py`；`tests/platform/test_student_timeline.py`；`tests/platform/test_student_snapshot_refresh.py`；`tests/platform/test_students_api.py`。
- 验收：模型/config/source hash 控制失效；旧重算不能覆盖新审核；limit=1/12/50 对同一节点不改数值，末节点与快照一致。
- 验证：API、快照并发、时间轴回归，未知时间和历史重述模式测试。

### T08：证据充分度与未知状态展示（M，依赖 T04c/T06/T07 的响应契约）

- 文件：`frontend/src/api/students.ts`；`frontend/src/pages/StudentDetailPage.tsx`；`frontend/src/pages/StudentProjectReportPage.tsx`；新 `frontend/tests/student-learning-evidence.test.mjs`；`tests/platform/test_frontend_students.py`。
- 验收：profile 估计与实测得分标识不同；显示考试数/题数与未知置信度，单卷不显示学习趋势；新前端可读取 v2 与 v3 响应。
- 验证：真实组件行为测试、build；隔离浏览器查看部分 profile、仅一卷、缺评分和历史重算前后结果。

### T09：Mastery 事件账本与校验（M，依赖 T00，可与 T01/T05 并行）

- 文件：`mastery_engine.py`；新 `backend/infrastructure/repositories/mastery_evidence.py`；新 `backend/domain/mastery_events.py`；新 `tests/platform/test_mastery_event_ledger.py`；`tests/platform/test_schema_migrations.py`。
- 验收：作用域唯一键和修订 CAS；同版本同 hash 重复、不同 hash 冲突；原表/迁移账本保留且 schema 升级幂等。
- 验证：两个独立数据库连接的并发修订、非法批次零写入。

### T10：Mastery 重放入库（M，依赖 T09）

- 文件：`mastery_engine.py`；`backend/application/mastery_service.py`；`backend/api/routers/mastery.py`；新 `tests/platform/test_mastery_event_replay.py`；`tests/platform/test_mastery_access_control.py`。
- 验收：重发不增样本、重做增新事件；乱序/修订/void/技能标签变化重算一致；镜像审计失败不重复提交已成功证据。
- 验证：F07/F08、同时间稳定排序、独立连接并发、受影响学生完整重放基准。

### T10b：所有事件生产者适配（M，依赖 T10）

- 文件：`mastery_engine.py`（CLI）；`temporal_analysis_demo.py`；`backend/api/routers/legacy.py`；新 `tests/platform/test_mastery_event_producers.py`。
- 验收：CLI 和 temporal 保留调用方稳定 ID、修订与作用域；缺 ID 明确拒绝；同一输入文件或请求重发零重复观测。历史迁移生产者在 T12b 单独适配。
- 验证：临时文件 CLI 重放、已认证 temporal API、未绑定身份入口仍拒绝；不创建新的无认证访问路径。

### T11：指定时刻与版本查询（M，依赖 T10）

- 文件：`mastery_api.py`；`backend/application/mastery_service.py`；`backend/api/routers/mastery.py`；新 `tests/platform/test_mastery_as_of.py`；`tests/platform/test_mastery_scope.py`。
- 验收：向量/报告/考试/temporal 的模型投影一致；未来记录、后来修订及半批版本受截止约束；recorded/as_of 数值分开，读取不写入、不重复衰减。
- 验证：F09/F10、迟到更正前后 data_version 查询、所有读写作用域边界。

### T12a：主库影子对比与历史评分审计（M，依赖 T04b/T07）

- 文件：`tools/rebuild_student_snapshots.py`；新 `tools/audit_learning_evidence.py`；新 `tests/modeling/test_learning_shadow_rebuild.py`；新 `docs/operations/learning-model-upgrade.md`。
- 验收：默认只读、显式范围、v2/v3 差异归因；疑似评分误判只列清单，不自动改已审核分数；来源变更时拒绝发布旧重算。
- 验证：临时库原 hash 不变、白名单学生应用及版本回退；真实库不作为测试夹具。

### T12b：Mastery 影子事件迁移（M，依赖 T10/T11）

- 文件：新 `tools/migrate_mastery_events.py`；新 `tests/platform/test_mastery_event_migration.py`；`tools/migrate_mastery_scope.py`；`docs/operations/mastery-scope-migration.md`。
- 验收：旧每技能行一对一稳定事件，重复迁移零新增；源库原行 ID/既有 mastery_migration_rows 可追溯；修订/删除后的新投影与账本对账。
- 验证：只读清单、影子重放、integrity_check、恢复后保留切换后新事件；不重新猜测历史身份。

### T13a：评测导出与防泄漏（M，依赖 T00/T05/T05b；可并行建立合成夹具，Mastery 真实导出另依赖 T10）

- 文件：新 `tools/export_learning_evaluation.py`；新 `tests/modeling/test_evaluation_split.py`；新 `docs/testing/learning-model-evaluation.md`。
- 验收：只读显式授权范围；按作答/考试分组与时间切分、特征可见时间约束；不可恢复历史被排除并报告，哈希/标签来源/缺失比例可复现。
- 验证：故意混入任务重跑、后到修订、跨教师同学号及未来数据时阻止泄漏。

### T13b：B1/B2/B3 效果对比（M，依赖 T06/T10/T13a 及审核数据就绪）

- 文件：新 `tools/evaluate_learning_models.py`；新 `backend/application/learning_model_candidates.py`；新 `tests/modeling/test_model_evaluation.py`；`docs/testing/learning-model-evaluation.md`（T13a 新建）。
- 验收：冻结 B1 预测适配器、两个校准目标、配置与测试集；输出分层指标、拒判覆盖与配对区间；数据不足明确报告不支持优劣结论。
- 验证：合成数据可复现、任何训练/调参读取测试标签的路径被拒绝；研究依赖如需新增，先限定离线环境及版本。

### T14：灰度、版本选择与回退（M，依赖 T03b/T04c/T08/T10b/T11/T12a/T12b；B 模型另依赖 T13b 效果门槛）

- 文件：`backend/config.py`；`backend/app_context.py`；`.env.example`；新 `tests/platform/test_learning_model_rollout.py`；`docs/operations/learning-model-upgrade.md`（T12a 新建）。
- 验收：前端先兼容后启用 v3，显式教师范围试点；读写算法/数据版本可查询；回退不丢失新事件、不复开无作用域接口。
- 验证：隔离完整流程、两版本影子快照重建、切换后新增与修订记录的恢复演练；回退不能重新启用已确认的评分或聚合错误。

### 并行与检查点

- 第一组：T00 完成后，评分组 T01→T02→T03→T03a→T04a→T04b；T03b/T04c 由前端负责人按依赖跟进；聚合组先做 T05；Mastery 组 T09→T10→T10b→T11。共享 demo/service.py、主库迁移和 mastery_engine.py 的编辑必须各自由单一负责人串行执行。
- 第二组：T04a 完成后聚合组串行做 T05b→T06→T07；响应契约稳定后前端 T08 可并行；T13a 合成评测夹具可以提前建立，真实数据验收等待不可变修订链。
- 检查点 A1：评分和证据契约测试通过，才能启用新聚合；A2：聚合/事件不变量通过，才能执行影子重算；A3：前端、API、恢复演练通过后，才能试点。
- 模型实验 T13b 不阻塞 A 的确定性修复；B 候选只有达到效果门槛才进入 T14。代码合入、真实数据迁移与算法切换是分别验收的动作。
- 原设计阶段只交付方案；用户随后授权业务代码实施。生产发布、真实数据迁移与候选模型效果实验仍分别验收，不因工具实现完成而视为已完成。

## 8. 验证命令与已知基线

实施时新测试创建后再运行对应路径，不能把尚不存在的测试记为已通过：

```powershell
python tools/run_isolated_platform_tests.py tests/modeling -q
python tools/run_isolated_platform_tests.py tests/demo -q
python tools/run_isolated_platform_tests.py tests/platform/test_student_state.py tests/platform/test_student_timeline.py tests/platform/test_students_api.py -q
python tools/run_isolated_platform_tests.py tests/platform/test_mastery_scope.py tests/platform/test_mastery_access_control.py tests/platform/test_mastery_scope_migration.py -q
python tools/run_isolated_platform_tests.py tests/platform -q
python tools/run_isolated_platform_tests.py test tests -q --tb=short
```

前端目录执行 `npm run test:behavior` 与 `npm run build`，再运行隔离浏览器场景。不要从根目录默认收集 outputs 内历史临时目录，不调用真实模型来跑回归。

此前源码回归为 374 passed / 4 既有 legacy failed；前端 15 行为测试与 build 通过。4 项旧失败见系统优化实施记录；需单独对齐当前自动选题/逐题路由/本地模型配置契约，不能修改用户配置或放宽无关断言来制造全绿。本方案新增任务不得增加未解释的失败。

## 9. 历史切换、回退和可预见风险

1. 获得本次维护范围后，暂停相关写入者，对主库、Mastery 和必要文件建立一致备份、版本与 hash 清单。
2. 先运行只读审计，输出异常评分、缺来源/时间、未解析身份/事件关系、预期被排除证据；不修改原评分。
3. 在影子副本计算 v3 快照与 Mastery 事件投影，记录每个变化由哪条规则造成。基于错误评分的历史报告需要教师重新审核后才能形成新有效修订；仅重算平均值不能恢复丢失的正确分数。
4. 逐教师试点，确认同学号隔离、知识点覆盖、未观测提示、重试/修订、查询时刻及恢复路径；达到门槛后再扩大。
5. 回退保持新事件账本继续可追溯，用通过证据不变量的兼容算法（优先 B1）从当前账本重建投影；不能把旧数据库备份直接覆盖掉切换后的新证据。若首次升级时只有带已知问题的 v2 可用，则暂停受影响的模型更新，提供标明过期/待核验的只读快照并继续保留新审核/事件，修复后重放；不重新启用错误清洗、缺失算零或重复计入。v2 重建仅用于影子对照，保留 v3 差异产物，作用域安全变更不回退。

| 风险 | 处理 |
| --- | --- |
| 新旧 value 含义不同，数值明显变化 | value_kind/source_version 明示，影子差异说明，不作为学生突然退步 |
| 缺真实考试时间或题目难度 | 时间来源降级和 unknown；难度用共享基线，不捏造个性化参数 |
| 教师审核也有噪声 | 双标与争议标签、错误分析，不把 approved 当绝对无误 |
| 少量样本拟合复杂模型 | 正则化/共享先验/分组验证；结果未证实则保持 B1 |
| 重放持锁较久 | 显式基准预算，超出后使用版本 CAS，保留完整原子发布 |
| 两条链路给出不同数值 | 分别展示证据指数与时序估计，不直接平均；注明各自来源和时间 |
| 旧评分已被错误规则覆盖且原始依据缺失 | 列为人工核验，不能声称算法自动恢复事实 |

## 10. 设计原则与待确认数据条件

- KISS：A 阶段先用明确的考试级聚合与原 EMA，避免同时换模型、换队列、换存储。
- DRY/SRP：统一证据校验；评分比较、报告聚合、事件重放分别承担单一职责。
- YAGNI：不提前建设深度训练平台、通用事件总线或知识图谱自动传播；升级以评测收益为准。
- 开闭与依赖方向：新模型作为可选择的纯计算策略，通过 AppContext 装配，业务路由不承载计算或 provider 细节。

实施 A 阶段可按本方案推进；B 阶段效果验收需要实际授权数据规模、可靠考试时间、题目重复覆盖与教师标签质量。缺失这些材料时仍能完成评测工具和合成验证，但不能承诺准确率提升或个性化参数有效。

本轮设计已分别经过评分证据、Mastery 事件设计和整体可实施性复核；补齐审核版本写入端、共享报告组件、主库修订正文、B1 预测适配器与两个独立校准标签。文档校验覆盖 23 项任务的依赖、现有/新增路径标记、文件范围、验收条件及本地链接。本轮未运行业务测试，文中测试命令属于实施阶段验收要求。

## 服务调用记录

- CodeGraph：核对 StudentState、Mastery 查询、时间轴和前端类型；未覆盖的新仓储目录使用本地定向读取。
- 本地工具与并行 agent：分别审查评分证据、Mastery 事件设计及整体计划；本轮不访问真实学生数据，不运行业务迁移。
- 研究依据沿用前一轮已打开的原论文；本轮没有新增外部模型调用。
