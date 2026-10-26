# 系统优化：实施与验证记录

日期：2026-09-14。基线提交：`333b9753cecf448dfc8c6eb8c46745c0e9e3c9ae`。

实施从已有未提交工作区继续，保留已有仓储拆分、批量任务、权限和 UI 改动；没有执行 Git 提交、生产数据迁移或真实模型调用。

## 隔离方式

`tools/run_isolated_platform_tests.py` 在启动 pytest 子进程之前设置临时主库、Mastery 库和文件存储，关闭自动 Worker，启用 mock；子进程退出后才清理目录，避免 Windows SQLite 文件句柄占用。它转发 pytest 退出码，不允许覆盖自身 `--basetemp`。

```powershell
python tools/run_isolated_platform_tests.py tests/platform -q
python tools/run_isolated_platform_tests.py tests/exam_generator -q
python tools/run_isolated_platform_tests.py test tests -q --tb=short
python tools/run_review_sandbox.py --scenario generation-failed --smoke
```

独立 `tools/run_review_sandbox.py` 启动真实 Flask API 和 Worker，使用合成学生、教师和可控假模型，只监听 `127.0.0.1`，禁用外部网络连接；Ctrl+C 结束后清理其独立临时目录。支持 `answers-slow`、`answers-fast`、`answers-failed`、`batches-mixed`、`generation-failed`。运行前先在 `frontend` 执行 `npm run build`。

浏览器前端夹具及实际操作证据见 [前端测试说明](../../frontend/tests/README.md)、[答案与审题](../../frontend/tests/browser/answer-review.md)、[批次与账号](../../frontend/tests/browser/task-center.md)、[真实 Flask 生成重试](../../frontend/tests/browser/generation-flask.md)。前端夹具用于控制网络时序，Flask sandbox 用于真实 API、事务和队列联调；两者均未调用收费模型。

## 本轮交付

| 问题/任务 | 实际实现与回归入口 |
| --- | --- |
| R01 / M1–M3 | Mastery owner/student_pk 隔离、整批授权与事务、无作用域入口拒绝、只读清单与影子迁移；`test_mastery_scope.py`、`test_mastery_access_control.py`、`test_mastery_scope_migration.py` |
| R02、R03 / F1、F2 | 显式退出 token、会话世代、取消查询与清缓存；前端真实 axios、QueryObserver 及 Edge 场景 |
| R04 / Q4、Q8 | Worker 异常隔离、一库一个消费进程、停止超时保留连接与锁、中断任务显式失败；`test_worker_lifecycle.py`、`test_job_attempt_fencing.py` |
| R05 / Q1–Q3 | 文件先准备，任务、文件记录与审计事务发布；`test_database_transactions.py`、`test_job_publication.py`、`test_batch_service.py` |
| R06 / D1 | 同卷 ZIP 使用 `combined_files`，保留真实输入校验；批量服务/API/ZIP 测试 |
| R07 / D2 | 每份报告独立 profile/trace 取样、旧版本快照自动刷新、显式范围重建工具；`test_student_state.py`、`test_student_snapshot_refresh.py` |
| R08 / S1 | 随机独占存储路径、发布失败仅清理本次文件；上传路径与并发回归 |
| R09 / D3 | 明确正误枚举，保留布尔/分数优先级；`report-normalizer.test.mjs` |
| R10 / D4 | 两种审查接口统一以 DB 为准，编辑保留 raw 扩展字段；`test_review_question_consistency.py`、MinerU 图片与答案回归 |
| R11 / Q5–Q7、Q9、Q10 | 状态 CAS+审计原子更新、项目命令统一发布与重试、删除/领取竞争、旧 attempt 拒绝回写；`test_project_commands.py`、`test_project_transition_atomicity.py`、`test_project_deletion_jobs.py` |
| R12 / G1–G3 | 独立生成任务表、输入快照、attempt 目录、成功清错、相同任务重试、下载限当前项目与对应 PDF；generation 系列测试和 Flask sandbox |
| R13 / D5 | 参考答案生成期间轮询、快速完成刷新、失败提示及重试；真实浏览器验证 |
| P1–P3 | 列表分组计数、轻量鉴权、仅活动批次轮询、批量报告 SQL 汇总 |

状态写入继续经过 `ProjectStateService.transition()`；非法操作返回 400，状态竞争和运行中删除返回 409。取消仅针对 queued，不新增运行中取消语义。重启不会自动重放中断模型调用。

最终交叉审查补充修复了三项边界：同批较早中断任务可按指定任务重试；存在活动任务时不能重置项目状态；并发 PDF 刷新使用独立临时产物，完整生成后原子替换。前端仅在服务端明确 `can_retry_generation` 时显示生成重试入口，避免将其它阶段的 error 当作生成失败。

## 最终验证结果

| 验证 | 结果 |
| --- | --- |
| `python tools/run_isolated_platform_tests.py test tests -q --tb=short` | **374 passed，4 failed，55.65 s**；失败均为下方列出的既有 legacy 断言，平台及 PDF 测试无失败 |
| `cd frontend` 后 `npm run test:behavior` | **15 passed**；含真实组件的生成失败重试入口、会话/cache、轮询与报告归一化 |
| `cd frontend` 后 `npm run build` | 通过；保留既有 chunk 大小警告 |
| `python tools/run_review_sandbox.py --scenario generation-failed --smoke` | 通过；真实 Flask/Worker 的生成失败、重试、内容/PDF 下载及会话撤销 |
| `python tools/run_review_sandbox.py --scenario answers-failed --smoke` | 通过；参考答案失败后重试，再生成试卷与 PDF、撤销会话 |
| Edge 真实页面操作 | 答案慢/快/失败刷新、审题编辑、切换账号缓存、活动批次轮询、真实 Flask 生成重试及预览通过；Markdown/PDF 下载请求 200，未核验浏览器下载落盘 |
| 独立授权 HTTP 下载 | 同一生成任务失败后重试成功；Markdown 200 / 53 字节，PDF 200 / application/pdf / 1,366 字节，含 `%PDF-1.3` 与 `%%EOF`；响应与 SHA-256 保存在浏览器 artifacts 目录 |
| 静态收口 | 132 个变更/新增文本文件通过 UTF-8 无 BOM、Python/JSON 语法检查；方案/ADR/验证记录链接有效，`git diff --check` 通过 |

并发回归覆盖独立数据库连接、Windows 跨进程锁和 Barrier/Event 控制的 PDF 交错渲染，未使用真实模型调用来代替确定性验证。浏览器 sandbox 已关闭，8021 端口无残留监听。

实现继续复用既有 SQLite、Worker 与 AppContext；通过事务和统一命令消除重复状态编排（DRY/SRP），用现有 owner/student_pk 建立隔离（KISS/YAGNI），没有新增外部队列或租户系统。

## 性能测量

以下为本机合成数据测量，不代表生产环境延迟承诺。

| 场景 | 原业务 SQL/请求 | 当前业务 SQL/请求 | 响应字节 | 本地耗时 |
| --- | --- | --- | --- | --- |
| 50 项目，每项目 3 题、1 答案 | 101 SQL | 3 SQL | 18,130 | 5 轮 median 0.438 ms，max 0.681 ms |
| 200 项目，每项目 3 题、1 答案 | 401 SQL | 3 SQL | 72,780 | 5 轮 median 1.890 ms，max 2.492 ms |
| 10 学生批量汇总 | 22 SQL | 3 SQL | 2,021 | 单次 0.418 ms |
| 100 学生批量汇总 | 随学生数线性增长 | 3 SQL | 16,515 | 单次 1.343 ms |
| 500 学生批量汇总 | 随学生数线性增长 | 3 SQL | 81,315 | 单次 5.418 ms |
| 20 批次（18 终态、2 活动） | 稳定每轮列表+20详情 | 稳定每轮2详情 | 见浏览器请求轨迹 | 活动批次间隔3秒 |

批次首载仍有列表与20详情共21次请求。终态批次停止轮询，重试后恢复，单批次失败不阻断其它进度。

## 历史数据及运行边界

- [Mastery 迁移操作说明](../operations/mastery-scope-migration.md)规定一致性备份、逐证据可信映射、影子重放与恢复。没有真实历史归属材料，不能猜测旧证据 owner；应用升级保留 legacy 表，新 API 不读取隔离数据。
- 学情旧快照升级至 `student_state_v2`；维护工具必须明确主库、owner 和学生列表，默认 dry-run。生产重建尚未运行。
- 已被旧版本覆盖的文件字节无法从数据库元信息恢复；需要原备份或重新上传。本轮没有改写既有材料。
- Windows 消费锁竞争、进程崩溃释放和停止超时已测试；Linux `flock` 分支尚未在 Linux 环境运行验证。
- Mastery 提交与主库审计仍不是跨库事务；`audit_recorded: false` 明确表示已提交但审计失败。客户端重放幂等和持久审计补写不在本轮范围。
- AnalysisWorkflow 的 `11_ingest_mastery_events` 仍为既有统计阶段，未新增自动入库；可信写入使用 MasteryService。独立 Mastery 与 approved 学情快照继续分离。

## 全量收集发现的既有问题

直接从根目录收集 pytest 会进入 `outputs/pytest_tmp/tmpwk1pbtn0` 并遇到 Windows 权限拒绝。本轮保留旧目录，改用明确源码目录 `test tests`。

扩展回归还单独复现了以下4项 legacy 失败，所涉及的 `demo/service.py`、两个测试文件及 `llm_config.json` 均无本轮差异；未通过修改用户模型配置或放宽断言掩盖失败：

1. `test_empty_selected_blocks_rejected`：旧断言要求空题块选择抛错，当前自动分析允许空选择。
2. `test_real_config_exposes_gemini_deepseek_fast_profiles`：本地 fast vision 推荐的是 Gemini text，旧断言固定为 DeepSeek fast。
3. `test_reference_answer_generate_runs_in_chunks`：旧用例设置旧分块属性，当前按 text/vision 路由逐题处理。
4. `test_reference_answer_generate_retries_missing_chunk_items_as_single_questions`：同样受当前逐题路由契约影响，首次调用已是单题。

后续应按当前 AI 路由契约重建独立配置夹具，并明确手动选题与自动分析的规则；本轮优化不宣称整个历史测试集全绿。

## 工具调用记录

- CodeGraph：定位符号、调用关系和项目结构；未覆盖的新仓储目录使用本地定向读取。
- Browser / Node runtime：操作 Edge 验证页面、网络请求和缓存行为；下载列表访问受策略限制，未绕过。
- 本地执行与并行子 agent：实现、独立复查、隔离 pytest、前端构建和 Flask 联调；无外部模型调用。
