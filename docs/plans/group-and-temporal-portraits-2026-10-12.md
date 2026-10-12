# 群体画像与时序画像优化方案

日期：2026-10-12

状态：设计与任务拆解，待评审；本轮未实施业务代码、切换模型或迁移真实数据。

架构决策：[ADR-0009：共享已审核证据视图](../adr/0009-reviewed-learning-portrait-views.md)

## 1. 目标、范围与默认假设

目标是让教师能够回答三个具体问题：本次考试哪些知识点需要集体讲评、哪些学生需要单独关注、某名学生在同一学科的哪些方面出现了有证据支持的表现变化。

默认采用“先单次考试群体，再固定班级跨考试”的实施顺序。用户若调整首期范围，只调整任务优先级和交付边界，不改变审核证据、作用域和分母规则。

- 面向现有教师端 Flask + React 应用，继续使用 SQLite、AppContext 和现有账号授权。
- 首期群体是同一 Paper Project 下已关联身份的提交学生，不将 grade 文本自动解释成班级实体。
- 个人时序优先完善 v3 的产品语义和可解释性；不重做已完成的事件账本、审核冻结和离线评测底座。
- 正式指标来自教师已审核评分；AI 画像与素养文字建议单独展示。
- 新功能使用真实 API 或明确空态。研发测试只使用隔离夹具；上线切换和真实数据重算单独验收。
- 固定班级、跨考试群体追踪列为第二期。自动学生聚类、跨校排名、预测掌握概率、AI 自动干预与教学效果因果判断不纳入前两期。

## 2. 已完成基础与本次增量

| 领域 | 当前工作区已有能力 | 本次需要补齐 |
| --- | --- | --- |
| 学生时序 | 学生详情、状态快照、时间线、强弱项、变化与证据题目 | 学科隔离、单次/累计双视图、完整历史、比较资格与修订提示 |
| v3 聚合 | 考试内有效得分归一、跨考试等权、实测/估计区分、未知状态 | 将考试级中间结果复用到群体画像，避免重新写一套评分规则 |
| 群体统计 | Mastery 单卷知识点汇总；批次成绩/单题统计导出 | 主库已审核口径、群体页面、学生等权、覆盖率、明细下钻 |
| 证据管理 | approved_report_revisions 冻结正文和任务输入、审核版本 | 稳定画像上下文、项目级批量选择、统一版本指纹 |
| Mastery | 独立事件库、幂等修订、重放、as_of 查询 | 保留可选模型估计层；本期不作为正式画像依赖 |
| 发布运维 | v3 owner 白名单、影子重建、回退暂停、评估工具 | 将新页面与查询范围加入灰度验收，收敛旧模拟入口 |

本轮之前的定向验证为 36 passed，覆盖状态、时序、v3、学生 API、前端静态入口、Mastery scope/as-of。它不是群体功能或浏览器端到端验收。本方案不把历史测试结果记为新功能通过。

## 3. 用户流程和页面设计

### 3.1 第一期：考试群体画像

入口放在试卷项目工作台的报告区域，路由建议为 /projects/:projectId/portrait。存在至少一份已审核证据即可查看，并持续显示审核覆盖情况，无需等待全体任务完成。

页面按教师决策顺序排列：

1. **范围与质量条**：试卷、科目、考试时间、统计截至时间、已关联提交人数、已审核人数、完整评分人数、待关联记录和缺失原因。
2. **考试概览**：同一有效试卷版本内的平均得分率、中位数、成绩区间分布。只对完整评分学生生成全卷分布；不完整评分者仍能贡献有效单题和知识点观测。
3. **知识点表现**：均值、表现区间人数、有效学生数、覆盖率；教师可分别按低得分率或受影响人数排序。首期不合成难解释的总风险分。
4. **学生 × 知识点矩阵**：颜色表示已审核得分指数，明确零分与无观测的不同样式；默认分页，每页最多 50 人、一次展示最多 20 个知识点。
5. **单题与错因**：每题平均得分率、满分人数占比、有效人数；错因优先按受影响学生人数展示，同时保留出现次数。AI 错因是诊断线索，未人工审核的诊断不称为已确认事实。
6. **证据下钻**：点知识点筛学生，点学生查看对应考试和冻结审核版本；复用 ReportView 与 MathText。不能跳到一个后来重跑的最新未审核报告并声称那是本指标证据。

页面必须有未提交/待关联、待审核、没有有效评分、低覆盖、不同试卷版本、权限不足和请求失败的可区分状态。没有全班应考名单时，不显示缺考率。

### 3.2 第一期：个人时序画像

继续使用 /students/:studentId；增加学科范围、知识点选择和展示时间窗。

- **单次表现**：每次考试在指定知识点上的观测得分指数，回答“这次表现如何”。
- **累计状态**：截至该考试或同时间考试组的历史考试等权状态，回答“已有证据整体如何”。
- **证据充分度**：考试数、评分点数、覆盖满分、最近观测、时间来源、缺失原因；不生成未经校准的置信百分比。
- **变化说明**：显示百分点差、比较范围和限制。两次考试称为“两次观测变化”，不自动升级为长期趋势或能力提升。
- **历史修订**：明确“按最新已审核证据重算”，展示最近审核时间与来源版本；旧分数可从保留的冻结审核版本查看。
- **更多历史**：首屏仍可显示最近 12 个节点，支持继续加载；只缩小展示日期范围，不改变节点的累计值。

旧 /mastery/:studentId 转向真实学生详情，/mastery 转向学生列表；用户不存在、无权限或尚无证据时走真实状态。正式页面移除 MOCK_SKILLS。独立 Mastery 若保留实验入口，必须清楚标识估计来源并读取真实接口。

### 3.3 第二期：固定班级和跨考试群体

新增教师所属班级、成员生效区间和考试应考名单快照。跨考试提供两种视角：

- **当次群体**：使用当次名单和有效观测，描述当时群体构成与表现。
- **共同学生**：只比较所选两次考试共同且有可比较证据的学生，显示共同人数、两边覆盖率和排除原因。

转班、转入、转出不改写以前的名单；当次群体均值变化不能自动称为教学效果。首版仅比较两次考试，满足规则后再扩展多次序列。

## 4. 统一证据和统计契约

### 4.1 正式证据资格

1. 读取主库冻结审核修订，校验项目、任务和学生均属于授权 owner；学生使用内部主键 student_pk，外部学号仅在 owner 内解析。
2. 同一 owner、学生、项目选一个最新有效审核发布，按冻结修订 revision_id 确定，不按任务完成时间选择。新任务尚未审核时，先前已审核证据继续有效；重跑不新增一次考试。
3. 缺评分、无法评分、待裁决、非法分值、冲突重复评分点不进入观测；明确审核零分有效。复用 learning_evidence 和 learning_aggregation 的规则。
4. 有叶子小题时不重复计父题；相同评分点去重。多知识点分配复用有效 skill_weights，否则采用现有等分策略并标识粗粒度归因。
5. legacy_unfrozen 不进入新版正式统计，返回待核验数量和兼容查看入口。不得用当前 analysis_results 自动补成当年冻结证据。
6. 数据源删除或作用域变动使相关视图失效。历史追溯只承诺仍保留且当前有权访问的证据。本期不新增完整的审核撤销业务；未来若引入撤销，应追加有状态的新修订。

### 4.2 冻结上下文与身份

拟在 approved_report_revisions 增加 learning_context_json 和 context_hash，沿用现有有序迁移机制与不可变修订语义。新审核冻结：student_pk、subject_key、知识点命名空间/定义版本、可用课程范围、题目与评分量尺 manifest、考试时间来源和精度。

- 题目和评分依据优先来自当次任务冻结输入；不得用当前可变试卷内容替换当次依据。
- subject 文本仅经过已登记的精确别名映射；未知科目单独列出，不模糊猜测。知识点中文名称仅作展示，不用于身份合并。
- 同 ID 改名可通过明确等价映射延续；拆分、合并和定义变化无明确映射时分段展示。
- 同一次审核的去重依据需包含正文与上下文 hash；分数相同而上下文变化不能被旧的仅正文去重逻辑吞掉。
- 旧修订不回填或修改正文。只有冻结 payload 已包含可验证元数据时才能解释对应范围，否则标记 unknown。历史上下文补录另走重新审核，不由读取请求写入。

### 4.3 分子、分母与缺失规则

设学生 i 在考试 e、知识点 k 上有有效叶子评分点 q，分配权重为 a(q,k)。

    单次知识点指数 r(i,e,k) = sum(a × score) / sum(a × max_score)
    群体知识点均值 G(e,k) = mean(r(i,e,k)，仅有效学生，每人一份)
    个人累计指数 C(i,k,t) = mean(r(i,e,k)，截至 t 的有效考试，每考试一份)

混合二元/分值量尺继续复用现有 equal_fraction_mixed_rubrics 策略，返回 scale_policy。上式适用于一致分值量尺；不能悄悄混算。跨知识点指标不能相加作为总分。

累计序列按 subject_key、技能定义、观测类型和兼容量尺分段；不兼容版本不能进入同一个累计均值。未知作用域保留为独立待确认记录，不因同为 unknown 而自动合并。考试内混合评分策略不意味着跨考试量尺自动兼容。

| 指标 | 分子/计算 | 分母 | 无观测与注意事项 |
| --- | --- | --- | --- |
| 提交学生审核覆盖 | 有冻结审核的不同学生数 | 本项目已关联身份的不同提交学生数 | 无提交返回 null；不称为班级审核覆盖 |
| 知识点观测覆盖 | 该知识点有有效评分的学生数 | 已审核学生数 | 展示 n/N 和未覆盖人数 |
| 知识点群体值 | 学生单次知识点指数之和 | 有效学生数 | 空集为 null，不能是 0 |
| 本次表现偏低占比 | 指数低于 0.6 的有效学生数 | 有效学生数 | 另列无观测人数；不称为稳定薄弱或预测风险 |
| 单题平均得分率 | 每名有效学生的该题得分率之和 | 该题有效学生数 | 同题量尺版本不一致则分组 |
| 单题满分率 | 达到该题满分的学生数 | 该题有效学生数 | 不把部分得分当满分正确 |
| 全卷成绩与分布 | 完整评分学生的全卷得分率 | 完整评分学生数 | 明确零分纳入；部分评分、选做规则未知不进入 |
| 错因受影响比例 | 带该错因的不同学生数 | 具有有效错因诊断的学生数 | 同时显示诊断覆盖率；多类可重叠，比例不要求加总为 100% |

0.6/0.8 仅作为沿用的展示区间，配置和版本可查询，不宣称它们经过能力校准。群体平均值同时展示有效人数和分布，避免均值遮蔽分化。样本少于 5 人时标注“小样本”，仍显示原始统计，不输出集体教学结论。

完整评分依据冻结 scoring manifest 判断，不能只检查“返回的题目是否都有分”。题目缺标签仍可进入总卷得分，但不进入知识点统计；展示知识点标签覆盖情况。不同试卷/量尺 manifest 的成绩分别展示，不跨版本给一个无条件均值。

### 4.4 跨考试比较资格

沿用 comparison_status：comparable、insufficient_evidence、not_comparable，补充结构化 reason_codes。

只有相同学科、相同或显式等价的技能定义、相同观测类型、兼容量尺、可确定先后时间的两次观测，才输出该知识点的表现差。整体变化还需相同比较知识点集合；可提供明确标注的共同知识点子集，但返回两边覆盖率。

- 技能未观测不能被判为下降；新增低分知识点不能自动解释成原有能力退步。
- 相同满分或都归一为百分比，不足以证明试卷难度相同。跨卷数值差称为“观测表现变化”，不称为能力增长。
- AI 画像估计、实测指数与 Mastery 时序估计不能连成同一序列。
- 没有审核过的素养量规及评分维度时，数学素养保留为 AI 建议或未知；不生成整体素养趋势。
- 题数、覆盖分值、时间精度不足时，展示数值和原因，取消强方向性标签；本期不引入自动长期趋势判定器。

## 5. 时间、版本和查询一致性

时间线以 observed_at 为主要发生时间，同时返回 time_source、time_precision、reviewed_at。submission/legacy_created_at 是展示回退来源，不能自动获得真实考试顺序的解释资格。缺发生时间的节点放入“时间待确认”区域。

日期级同一天的考试或同一无法区分先后的时间组成并列组：单次表现分别展示，累计状态展示该组结束后的值。技术排序使用稳定项目/修订 ID，但不据此生成组内进退结论。不同考试业务身份不能因同一天而合并为一次考试。

新响应统一返回 metadata：schema_version、basis、scope、algorithm_version、config_hash、revision_cutoff、source_hash、generated_at；有名单时附 roster_hash。source_hash 包含选中的审核修订、冻结上下文及适用成员信息，不是只有 MAX(revision_id)。

- 同一项目的概览、矩阵、明细和导出绑定项目来源版本；同一学生范围的状态和时间线绑定学生来源版本。一次查询在一致读取快照内取得数据，不使用写事务锁整段计算。
- 先请求概览或 scoped state，由服务端签发 version_token；后续关联请求包含 expected_version。个人首页先取 state，再用该 token 获取首屏 timeline；无法复现该版本时统一返回 409，由前端整体刷新关联区域。项目与学生范围不同，不要求两者 source_hash 相同，而以冻结 revision_id、context_hash 及考试级指标对账。
- 游标携带作用域、筛选 hash、来源版本和末节点稳定键，服务端重新校验全部查询边界；token 只用于一致性，不替代资源授权，也不允许调用方借 token 扩大范围。limit 默认 12、上限 50，矩阵学生分页默认 50、上限 100。
- 后续请求的相关审核、成员或上下文已变，返回 409 PORTRAIT_VERSION_CHANGED；前端提示刷新并重新取首页，不拼接新旧页面。无关项目的新审核不应让本项目游标失效。
- 用户修改展示起止日期仅裁剪输出；累计计算保留日期窗之前的有效历史。第一期不增加“按所选窗口重新估算累计值”的隐式行为。
- 历史早期审核修订后，相关后续累计节点重算。首次按需计算，不落一个可能半更新的群体快照；性能达到需要缓存时再增加按版本原子发布的派生缓存。
- 老的学生总快照继续作为兼容视图。新按学科请求不读取或覆盖该跨学科快照；当前快照主键没有学科维度，不能拿它充当已隔离缓存。

## 6. 模块与 API 设计

### 6.1 模块职责

| 组件 | 职责及复用 |
| --- | --- |
| backend/domain/portraits.py（新增） | 作用域、指标、比较原因和查询版本 DTO；纯类型与校验契约 |
| backend/application/learning_aggregation.py（现有） | 提取可复用的考试级观测构建函数，保留 LearningAccumulator；不复制评分清洗 |
| backend/application/ports/learning_evidence.py（新增） | 显式范围的已审核证据读取接口 |
| backend/infrastructure/repositories/learning_portraits.py（新增） | 项目/学生批量读冻结修订、版本和当前可见成员；避免每学生一次查询 |
| backend/application/group_portrait_service.py（新增） | 学生等权群体聚合、覆盖、分布、明细筛选；不执行 HTTP 或 AI 调用 |
| backend/application/student_state_service.py（现有） | 接入作用域化证据读取，构建双序列及比较资格；兼容原有未筛选请求 |
| backend/api/routers/learning_portraits.py（新增） | 项目画像与审核证据路由，每条路由显式执行项目/学生资源授权 |
| backend/app_context.py（现有） | 装配新服务与仓储；路由不手动创建实例 |
| frontend/src/api/portraits.ts、components/portrait/（新增） | 共用响应类型、API 包装和指标/证据展示；继续用 client.ts、ReportView、MathText |

### 6.2 接口契约草案

保持项目现有 snake_case 字段及 ok/data、ok/error 响应格式。以下均是拟新增/扩展接口，不代表当前可调用。

| 接口 | 输入与输出 | 边界 |
| --- | --- | --- |
| GET /api/v1/learning-portraits/capabilities | 返回当前用户的 group_portrait、scoped_timeline、paused 及原因；项目上下文可传 project_id 并先验证访问权 | 能力声明与接口使用同一门控；直接请求未启用能力返回明确未启用状态 |
| GET /api/v1/paper-projects/{project_id}/portrait | 量尺 manifest 筛选、expected_version 可选；返回概览、覆盖、知识点列表、版本 metadata 和 version_token | 登录 + _require_project_access；owner 从项目解析 |
| GET /api/v1/paper-projects/{project_id}/portrait/students | skill_key、表现区间、cursor、limit、expected_version；返回学生指标页 | 先授权后聚合与筛选；只返回同 owner 的成员 |
| GET /api/v1/paper-projects/{project_id}/approved-reports/{revision_id} | 返回该冻结审核版本及来源信息，供证据下钻 | 同时验证 revision 属于项目、owner、可见学生；不接受文件路径 |
| GET /api/v1/students/{student_id}/state（扩展） | subject_key、expected_version 可选；新模式返回 scope、quality、实测/估计分离、版本和 version_token | 沿用当前学生 owner 规则；未筛选的旧调用保留兼容行为 |
| GET /api/v1/students/{student_id}/timeline（扩展） | subject_key、skill_key、display_from/to、cursor、limit、expected_version；新增 assessment_summary、cumulative_summary、reason_codes | 首屏也校验版本；原 summary/delta 字段兼容；新 UI 明确选择双视图，禁止空值补零 |
| GET /api/v1/paper-projects/{project_id}/portrait/export | format=json、expected_version；首期只导出已有结构化画像数据 | 和屏幕相同权限、范围和版本，数据变化返回 409 |

知识点和评分版本列表带有效人数；大结果列表必须有分页或明确上限及更多数据标识，不能静默截断。错误状态至少覆盖 400 参数/游标非法、401 未登录、403 无权限、404 资源不存在、409 版本变化。无数据是成功响应的明确 empty/insufficient 状态，不是服务异常。

管理员对项目画像依项目授权解析 owner，不使用管理员自己的 ID 代替项目 owner；学生接口沿用现有个人作用域，不在本轮顺便开放任意跨 owner 查询。所有汇总、人数、下载和证据接口使用同一授权范围，不能先算全量再隐藏姓名。

### 6.3 第二期数据扩展

拟新增以下关系，精确 DDL 在对应任务中固化并测试迁移：

- learning_groups：group_id、owner_user_id、name、term_key、archived_at、version。
- learning_group_memberships：group_id、student_pk、valid_from、valid_to；同一成员区间不得重叠，变更保留审计。
- learning_group_assessment_rosters：group_id、project_id、revision、member_ids_json、membership_version、created_at、source_hash；应考名单为版本化快照，旧版本不被转班操作覆盖。

班级仅由同 owner 学生组成；归属检查不能仅依赖 SQLite 外键。归档代替删除历史。应考名单建立后，审核覆盖率才可采用当次应考人数作分母。当前数据库迁移机制已有 schema_version，应追加有序迁移，不能依赖过时文档中“没有迁移版本表”的描述。

## 7. 分阶段任务、依赖和验收

所有任务均为待实施。S 为 1–2 个主要文件，M 为 3–5 个主要文件；测试文件计入范围。若落地时超过 5 个独立文件，继续拆分，不扩大单个执行任务。共享的 db.py、app_context.py、learning_aggregation.py、App.tsx 由指定负责人串行合并。

表中后端路径均相对 backend/，前端 pages/、api/、hooks/、components/ 均相对 frontend/src/；test_*.py 未写目录时属于 tests/platform/。learning_portraits.py 的路由与仓储必须按目录区分。A0 固定版本 token/游标 DTO 与校验契约；A4、B1 分别实现项目、学生范围的协议，不增加独立签名密钥或让 token 承担鉴权职责。

### 阶段 A：统一证据，交付考试群体画像

| 任务 | 范围与依赖 | 主要文件（新增标为“新”） | 验收与验证 |
| --- | --- | --- | --- |
| A0 冻结观测与响应契约（M） | 无 | domain/portraits.py（新）；learning_aggregation.py；domain/learning_evidence.py；tests/modeling/test_portrait_metrics.py（新）；frontend/src/api/portraits.ts（新） | 暴露考试级纯观测函数；零分/缺失/父子题/多标签规则有反例测试；现有 v3 回归不变 |
| A1 冻结画像上下文（M） | A0 | infrastructure/db.py；repositories/approved_evidence.py；domain/portraits.py；tests/platform/test_learning_schema_migrations.py；test_approved_evidence_revisions.py | 新审核同时冻结 scope/量尺/时间精度；正文相同上下文改变能形成新修订；旧行与 hash 不变，迁移幂等 |
| A2 批量读取正式证据（M） | A1 | application/ports/learning_evidence.py（新）；repositories/learning_portraits.py（新）；repositories/__init__.py；tests/platform/test_portrait_evidence_queries.py（新） | 最新审核选择、重复任务、旧 unfrozen 排除与 owner 隔离；项目证据 SQL 次数不随学生数线性增长 |
| A3 群体聚合服务（S） | A2 | application/group_portrait_service.py（新）；tests/modeling/test_group_portrait.py（新） | 学生等权、所有分母、完整评分分布、不同量尺分组通过手算夹具 |
| A4 项目画像 API（M） | A3 | api/routers/learning_portraits.py（新）；main.py；app_context.py；tests/platform/test_group_portrait_api.py（新） | 装配服务与证据 port；实现能力声明、后端门控及项目版本协议；匿名/跨 owner/篡改筛选被拒；版本变化与空态响应正确 |
| A5 群体页面首版（M） | A4 | pages/GroupPortraitPage.tsx（新）；api/portraits.ts；App.tsx；ProjectWorkspace.tsx；frontend/tests/group-portrait.test.mjs（新） | 按能力显示入口与暂停状态；教师可查看概览、知识点和学生矩阵；无观测不着零分色；前端行为测试和 build |
| A6 精确审核证据 API（M） | A4 | api/routers/learning_portraits.py；application/group_portrait_service.py；tests/platform/test_group_portrait_api.py | 返回请求的冻结 revision/context；后续未审核重跑不改变下钻；跨项目或 owner 请求被拒 |
| A7 审核证据下钻页面（M） | A5、A6 | api/portraits.ts；components/portrait/PortraitEvidence.tsx（新）；pages/GroupPortraitPage.tsx；frontend/tests/group-portrait.test.mjs | 点选显示冻结版本并复用 ReportView；真实浏览器验证项目→知识点→学生→证据 |

检查点 A1（A0–A2）：契约和批量读取测试通过后才能并行群体计算与个人时序。检查点 A2（A3–A4）：API 数值和权限用同一夹具验证。检查点 A3（A5–A7）：完成可操作的第一条端到端路径。

### 阶段 B：完善个人时序和统一出口

| 任务 | 范围与依赖 | 主要文件 | 验收与验证 |
| --- | --- | --- | --- |
| B0 作用域与双序列（M） | A2；可与 A3 并行 | application/learning_aggregation.py；application/student_state_service.py；app_context.py；tests/modeling/test_portrait_comparison.py（新）；test_student_timeline.py | 接入证据 port；学科/量尺不混算；40%、80% 单次值与 40%、60% 累计值区分；时间窗不重置历史；既有 v3 测试继续运行 |
| B1 分页和数据版本 API（M） | B0、A4 | api/routers/students.py；frontend/src/api/students.ts；hooks/useStudents.ts；hooks/queryKeys.ts；test_students_api.py | 接入 A4 能力门控；state 签发版本、首屏/分页 timeline 校验 expected_version；scoped GET 不覆盖旧快照；来源变化 409；查询键包含 scope/筛选/版本 |
| B2 时序页面与入口收敛（M） | B1 | StudentDetailPage.tsx；components/portrait/TimelineView.tsx（新）；MasteryPage.tsx；frontend/tests/student-learning-evidence.test.mjs；test_frontend_students.py | 按能力启用新视图；先 state 后同版本 timeline，409 整体刷新；双视图、比较原因、继续加载、暂停与旧入口重定向通过行为/浏览器检查与 build |
| B3 画像一致导出（M） | A7、B1 | api/routers/learning_portraits.py；frontend/src/api/portraits.ts；GroupPortraitPage.tsx；TaskCenter.tsx；test_group_portrait_api.py | JSON 与屏幕同 scope/hash/分母；版本变化拒绝旧导出；旧批次下载明确标为任务结果汇总，不冒充已审核群体画像 |
| B4 性能与一致性验收（M） | A7、B2、B3 | tests/platform/test_portrait_query_counts.py（新）；tests/modeling/test_portrait_scale.py（新）；frontend/tests/browser/portrait-fixture-server.mjs（新）；frontend/tests/browser/portraits.md（新） | 记录 50/200/500 人、12/50/200 次考试基准；复核矩阵分页、查询数、导出和修订；证据写入验收记录 |

检查点 B1（B0–B2）：同一冻结考试证据在个人单次视图与群体学生明细完全一致。检查点 B2（B3–B4）：导出、分页和浏览器主流程完成，才进入灰度准备。

### 阶段 C：固定班级跨考试

| 任务 | 范围与依赖 | 主要文件 | 验收与验证 |
| --- | --- | --- | --- |
| C0 成员历史与名单（M） | B4；可先设计，后实施 | db.py；repositories/learning_groups.py（新）；tests/platform/test_learning_group_memberships.py（新） | 转入/转出、区间冲突、同 owner 约束、名单快照和迁移幂等 |
| C1 班级管理 API（M） | C0 | application/learning_group_service.py（新）；routers/learning_groups.py（新）；app_context.py；main.py；test_learning_groups_api.py（新） | 创建、成员变更、绑定同 owner 项目及归档可用，旧名单不被覆盖 |
| C2 班级入口（M） | C1 | pages/LearningGroupPage.tsx（新）；api/learningGroups.ts（新）；App.tsx；components/layout/AppShell.tsx；frontend/tests/learning-groups.test.mjs（新） | 教师可维护班级、确认应考名单并进入考试画像；实际班级覆盖分母清楚 |
| C3 共同学生比较 API（M） | C2 | learning_group_service.py；group_portrait_service.py；routers/learning_groups.py；tests/modeling/test_group_comparison.py（新） | 两次实际群体/共同学生独立计算；不同量尺、缺考、低共同覆盖显式说明；不推断教学效果 |
| C4 跨考试比较页面（M） | C3 | LearningGroupPage.tsx；api/learningGroups.ts；components/portrait/GroupComparison.tsx（新）；frontend/tests/learning-groups.test.mjs | 两次考试切换、共同人数、覆盖率、不可比原因和明细下钻完成浏览器验收 |

检查点 C1（C0–C2）：真实的名单语义成立后才提供班级覆盖率。检查点 C2（C3–C4）：成员变化不会制造虚假学习变化。

### 阶段 D：灰度与后续模型能力

| 任务 | 范围与依赖 | 主要文件 | 验收与验证 |
| --- | --- | --- | --- |
| D0 试点与回退（M） | B4 可发布第一期；第二期另验收 C4 | config.py；.env.example；tools/rebuild_student_snapshots.py；test_learning_model_rollout.py；docs/operations/learning-model-upgrade.md | 配置默认关闭并复用 v3 owner 白名单；验证 A4/B1 门控与 A5/B2 入口一致；影子差异可解释；回退保留证据与暂停/历史版本。门控接线归前述任务，本项负责配置和发布验证 |

实施期再按实际任务量估工期，本设计不承诺未经开发验证的日历日期。优先级为 A + B + D0，随后 C；C 不阻塞单次考试群体功能。

模型估计作为后续独立课题：只有明确要在产品展示 Mastery 估计、真实数据效果验收合格后，再设计“审核修订→稳定事件 ID/修订→可重试投递→独立库”的接线。它需要明确跨库部分成功、补偿与对账，不能简单塞入现有评分审核事务。继续复用已有事件账本和离线工具；本轮不新增 outbox、队列或训练平台。

## 8. 必须通过的反例

| 情景 | 期望结果 |
| --- | --- |
| A 有 10 个观测、B 有 1 个，单次知识点指数分别 80%、20% | 群体值为 50%，不按原始记录数加权 |
| 10 名已关联提交学生，6 人审核，4 人有某技能观测 | 审核覆盖 6/10，知识点覆盖 4/6，知识点均值分母 4 |
| 一人明确零分，一人缺评分 | 零分计入，缺评分排除，界面及 JSON 可区分 |
| 题目总共有 10 题，只返回 8 题且均已评分 | 不误判全卷完整；8 题可贡献局部统计 |
| 同生同项目重跑三次，新运行还没审核 | 仍只用旧已审核的一份；审核新结果后替换，不累加 |
| 同名不同内部学生，或不同教师相同学号 | 分别处理；任何汇总、分页、下载均不跨 owner |
| 数学与物理同名技能，或技能定义发生拆分 | 不按名称合并；无显式等价映射则分段 |
| 两次成绩 40%、80% | 单次表现差 40 个百分点；累计第二点为 60%，与第一点差 20 个百分点 |
| 旧量尺两次为 40%、80%，新不兼容量尺为 90% | 旧序列累计仍为 60%，新序列从 90% 开始，不显示混算的 70% |
| 新考试只新增一个低分技能 | 标记覆盖改变，不宣称原有技能退步 |
| 两次考试日期相同但无法确定先后 | 展示并列，累计用组后值，不输出组内进退 |
| 修改一月审核，二月和三月已经存在 | 全部相关后续累计值一致更新；旧分页/导出 token 失效 |
| state 返回后、首屏 timeline 请求前发生相关新审核 | timeline 返回 409；前端整体刷新，不能同时展示旧状态与新时间线 |
| 筛选近一个月或修改每页数量 | 同一节点的历史累计值不变 |
| 高均值班级转入一名低分学生 | 当次群体构成变化可见；共同学生比较不把转入影响当退步 |
| 正文分数没改，审核确认的量尺或学科改了 | 新上下文形成新修订，视图失效并显示比较分界 |
| 所有观测都无效 | 显示暂无有效评分，不显示平均零分或全体高风险 |

## 9. 验证命令、性能目标和发布条件

新增测试文件在相应任务创建后才执行并记录结果。隔离测试入口防止导入 Flask 时触及真实 app.db/mastery.db。

    python tools/run_isolated_platform_tests.py tests/modeling tests/platform/test_student_state.py tests/platform/test_student_state_v3.py tests/platform/test_student_timeline.py tests/platform/test_student_snapshot_refresh.py tests/platform/test_students_api.py tests/platform/test_approved_evidence_revisions.py tests/platform/test_learning_model_rollout.py -q

新增功能对应命令（路径创建后）：

    python tools/run_isolated_platform_tests.py tests/modeling/test_portrait_metrics.py tests/modeling/test_group_portrait.py tests/modeling/test_portrait_comparison.py tests/platform/test_portrait_evidence_queries.py tests/platform/test_group_portrait_api.py tests/platform/test_portrait_query_counts.py -q

前端在 frontend 目录执行：

    npm run test:behavior
    npm run build

浏览器隔离验收至少覆盖项目→群体→学生证据、单次/累计切换、超过 12 次历史、未知与零分、审核修订后刷新、未授权访问。Python 静态源码断言不能代替浏览器验收。

性能为拟定验收预算，不是当前测量结果：固定本地环境、mock/无模型调用下，500 人 × 50 评分点的概览 API P95 目标不高于 1 秒；12 节点首屏响应不返回全部历史报告正文；群体概览证据读取不出现按学生数增长的 N+1。至少 20 次独立样本，记录环境、P50/P95、峰值内存和 SQL 数。未达目标时先优化批量读取、分页与响应体，再决定派生缓存，不直接引入外部队列。

第一期发布条件：

- 指标手算反例、审核修订一致性、owner 隔离和相关旧回归通过。
- 新群体学生值与个人单次值一致；页面、导出和证据来源可对账。
- 真实浏览器流程和前端构建通过；正式入口不出现模拟学情。
- 固定合成/脱敏样本完成 v2/v3 影子差异解释。真实库试点另执行现有审计、备份、显式范围重算和恢复程序。
- 回退保留已审核修订；已产生 v3 的学生按现有暂停机制处理，不盲目恢复已知有问题的旧算法。
- 未完成真实效果评估前，所有页面用审核得分指数/观测表现措辞，不发布掌握概率或准确率提升承诺。

## 10. 风险、设计取舍与后续决策

| 风险 | 处理 |
| --- | --- |
| 旧数据缺冻结正文或学科/量尺 | 未知和待核验显式显示；不自动补历史事实 |
| 少数高题量学生支配群体均值 | 先按学生考试知识点聚合，再学生等权 |
| 时间窗、分页、审核版本改变数值解释 | 展示窗与统计范围分离；来源指纹及一致读取 |
| 未校准阈值被当作诊断 | 使用表现区间，显示样本与覆盖，取消稳定能力标签 |
| 新旧入口同时给出不同百分比 | 默认正式入口收敛到已审核证据，兼容接口注明来源 |
| 班级成员和卷面变化造成伪趋势 | 名单版本、共同学生视角和比较资格门控 |
| 多 agent 同改共享文件 | 契约先定，计算层负责人统一合并；数据库迁移串行 |

首期无需等待复杂模型研究。需要后续与业务确认的参数只有：是否将固定班级提前到首期、校内知识点/学科登记口径、预计单群体规模、教师是否需要纸质导出。当前方案分别采用分期班级、保守身份映射、500 人验收夹具和 JSON 首期导出；这些是假设，不是已确认业务事实。

本方案应用 KISS（先交付项目群体与按需查询）、DRY（共享审核与考试级观测）、SRP（读取/计算/展示分层）和 YAGNI（延后复杂模型、通用事件总线与大平台）。

## 11. 依据与本轮记录

- [学情建模优化计划](learning-model-optimization-2026-09-14.md)、[实施验证](../testing/learning-model-implementation.md)、[灰度与恢复](../operations/learning-model-upgrade.md)、[离线评估边界](../testing/learning-model-evaluation.md)。
- 源码依据：StudentStateService、StudentTimelineService、LearningAccumulator、MasteryService、AnalysisReviewRepository、freeze_approval、学生详情页和当前路由。
- 当前工作区含未提交修改，本方案以工作区源码为准，不代表部署版本。
- 本轮使用规划、规格、接口设计和文档技能；群体与时序分别进行并行设计审查，主 agent 合并边界与任务。未新增业务实现或运行真实数据操作。
- CodeGraph 用于结构定位；未覆盖拆分后的仓储定义时，定向读取已知本地文件。方案完成后检查文档链接、任务路径与 Markdown；业务测试仅作为未来验收命令。
