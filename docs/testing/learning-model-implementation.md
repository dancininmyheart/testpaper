# 学情建模优化实施验证

日期：2026-09-14。对应 [优化方案](../plans/learning-model-optimization-2026-09-14.md)。用户随后授权实施；此次仅修改工作区代码、文档和合成测试，未迁移真实学生数据或调用真实模型训练。

## 交付与关键证据

| 范围 | 实现与验证 |
| --- | --- |
| T00/T01 | 共享 `learning_evidence` 契约、合成反例清单、保守数学答案比较；明确 unknown/无效值/部分得分 |
| T02/T03/T03a/T03b | 小题唯一键迁移与保留行 ID、逐题来源/hash、版本审核事务、前端冲突刷新 |
| T04a/T04b/T04c | 缺失与无法评分门控、诊断保留来源、人工改分 CAS、原候选保留、实际报告总分行为验证 |
| T05/T05b | 可选 assessment_time 和服务器 submission_time；冻结审核修订与原子快照，失败注入验证零部分提交 |
| T06/T07/T08 | 纯函数考试聚合、父子题去重、未知置信度、单卷无趋势、分页稳定、v2/v3 展示兼容 |
| T09/T10/T10b/T11 | Mastery 不可变事件、修订幂等、整批版本、乱序重放、发生时刻与知识截止查询、全部生产者接线 |
| T12a/T12b/T14 | 只读审计、影子重建/迁移、owner 白名单、配置版本、回退暂停和保留新证据 |
| T13a/T13b | 冻结证据导出、防泄漏切分、常数/单调适配/LKT 离线基线和独立评分可靠性指标；仅合成验证，真实效果实验待审核数据就绪 |

主要新增后端测试位于 `tests/modeling/`、`tests/platform/test_approved_evidence_revisions.py`、`test_learning_review_api.py`、`test_learning_model_rollout.py`、`test_learning_shadow_rebuild.py`、`test_student_state_v3.py`、`test_reference_approval_versions.py` 和 `test_mastery_event_*.py`。原设计中的个别测试文件合并到这些路径，未创建空占位测试。

## 本轮发现并关闭的反例

- 五题同卷不会产生五次考试或置信度 100%；题序颠倒、重复题行、无关考试插入不改变知识点值。
- 一个知识点只有 profile 不遮蔽其他知识点的实际评分；缺评分或候选不进入实测弱项/优势项。
- 有小题时不累计父题总分；无评分小题不能继承父题分数。重复题身份携带冲突分值/技能权重时排除并记录原因。
- 不合法技能权重回退等贡献时明确标粗归因；混量尺策略改变不宣称学习进步。
- 已批准报告的原始 job result 被更新后，历史修订正文不变；人工改分遇旧 hash 返回 409。
- 人工改分、批准修订、兼容审核表与学情快照在一笔事务中；投影失败全部回滚。
- v3 时间线 limit=1 与完整历史末节点相同，数据/配置变化刷新快照；回退后新增证据仍保存，重新启用 v3 后全部重放。
- 运行中的任务不能被人工确认或覆盖；真实 Flask API 验证评分发布后 v3 快照与时间线摘要相同。
- 离线 paper 切分在分组后重建特征，严格只用训练组历史；翻转测试标签不改变训练特征或参数。
- 前端旧“空分数补零”源码字串断言替换为真实 normalizer 行为验证；扣分推导仍正确，未评分候选排除。

## 验证执行

使用 `tools/run_isolated_platform_tests.py` 创建临时主库、Mastery 库、存储目录和 pytest basetemp，禁用 worker/真实模型；Windows 子进程显式 UTF-8。没有使用项目 `outputs/platform` 或根目录真实 `mastery.db` 作为夹具。

```powershell
python tools/run_isolated_platform_tests.py test tests -q --tb=short
cd frontend
npm run test:behavior
npm run build
```

前端 32 项行为测试及生产构建通过，包括可选 assessmentTime 的真实 FormData 透传。真实 Edge + React 的受控 API 场景包括参考版本竞争、人工小题改分、未评分总分排除、v3 未知/实测零分、v2 兼容、暂停快照；[浏览器记录与截图](../../frontend/tests/browser/learning-evidence.md)。这是合成 API 页面验收；真实 Flask 的权限、事务和版本契约另由隔离 API 测试验证。

全源回归第一次完成为 478 passed / 5 failed，其中 4 项为之前已知 legacy 基线，第 5 项是已替换的旧前端源码字串断言。最终复核结果在本文末尾记录。

已有 4 项失败：`test_empty_selected_blocks_rejected`、`test_real_config_exposes_gemini_deepseek_fast_profiles`、`test_reference_answer_generate_runs_in_chunks`、`test_reference_answer_generate_retries_missing_chunk_items_as_single_questions`。原因分别为当前自动抽题行为、本地 profile 推荐配置、逐题文本/视觉路由与旧分块断言不一致；没有修改用户模型配置或放宽这些断言。

## 工程边界

共享纯证据与聚合函数消除重复规则；路由负责请求契约，审核由事务编排，参考和事件保存独立版本。保持主库与 Mastery 分离，不引入队列、CAS 引擎或在线训练依赖。当前数值仍为描述性审核得分指数，不能称为已校准掌握概率。

新增迁移保留旧数据，生产开关默认兼容；迁移和切换步骤见 [运行说明](../operations/learning-model-upgrade.md)。Mastery 本地重放性能测量是临时库基准，不是生产延迟保证。

v3 时间线按顺序解析每份报告一次，累计分值/题数和来源摘要；只保留请求页数的节点，避免重扫前缀或复制全部历史证据。单次纯函数合成测量（Windows，本地 Python，单知识点，每卷一题，包含每次累积状态输出）：1,000 节点 41.38ms、5,000 节点 225.15ms。未计数据库/网络开销，不能用作生产 P95。Mastery 每档 20 个独立临时库的事务测量和限制见 [性能记录](../operations/mastery-event-ledger.md#本地性能证据)。

工具记录：CodeGraph 用于局部结构定位；本地 PowerShell/Python/Node 用于编辑、隔离测试与构建；浏览器检查仅操作本地合成夹具。未查询外部技术服务、未发送外部消息。

## 最终复核

`python tools/run_isolated_platform_tests.py test tests -q --tb=short`：**496 passed / 4 failed，69.23s**。失败项恰为上述 4 项既有基线，没有新增失败。最终新增与改动覆盖的后端测试已包含在本次完整收集中。

`git diff --check` 通过；本轮主库/聚合/运行工具/对应文档与测试共 31 个文件已核验 UTF-8 无 BOM，前端负责人另核验 18 个文件。运行说明、实施记录、评估说明与计划的本地 Markdown 链接均存在。未提交 Git、部署服务或切换真实模型开关。
