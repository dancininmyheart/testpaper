# Testpaper 系统优化实施方案

日期：2026-09-14

状态：本轮代码与隔离环境验收已完成；4 项既有 legacy 测试失败已记录，生产历史数据未切换

依据：本轮代码评审确认的 13 项问题，以及隔离数据库、真实输入校验和前端运行时复现。

交付与最终验证见[实施记录](../testing/system-optimization-baseline.md)：源码回归 374 项通过、4 项既有失败，前端行为测试 15 项通过，生产构建通过。

## 1. 目标与范围

按“安全与可用性 → 数据和状态正确性 → 生成任务可靠性 → 性能”四个阶段推进。每个任务交付实现、回归用例和验证记录，避免一次改动覆盖整个系统。

成功标准：

1. 教师之间的数据隔离贯穿会话、缓存、API 和 Mastery 存储；退出后原会话失效。
2. 不完整输入、非法状态和失败请求不发布任务；单个任务失败不终止消费线程，旧执行不能覆盖新结果。
3. 审题、评分、参考答案和学情使用正确数据；历史可修复数据得到重建，无法恢复的数据有明确清单。
4. 相似卷可持久化跟踪、重试和恢复；性能优化以 SQL/请求数量及基准测量验收。

方案假设与边界：

- 继续使用 Flask、React、SQLite、现有进程内 Worker；一个数据库由一个消费进程持有，进程内允许多线程。
- 复用现有教师归属和 students.id。Mastery 独立库与主库 approved review/student_state_snapshots 保持分离。
- 新能力通过 AppContext 装配；router 负责请求与授权，application 负责业务编排，domain 保持纯规则。
- 本轮不包含 DemoService 全量迁移、框架替换、Redis/Celery、生产依赖升级或大规模 UI 重写。
- 本文件和两份 ADR 是实施依据；用户已授权开始实施。代码与隔离数据验证在本轮交付，生产数据切换须依照备份、影子库验证和恢复流程单独执行。
- 工作区已有大量未提交改动，实施从当前快照建立基线，保留用户既有修改；本轮未执行 Git 提交。

设计依据：

- [ADR-0007：Mastery 身份隔离](../adr/0007-mastery-owner-isolation.md)
- [ADR-0008：任务、项目状态与 Worker 一致性](../adr/0008-atomic-jobs-and-project-state.md)

规划时的源码基线：仓储已位于 backend/infrastructure/repositories/；Database 已有 schema_version 迁移计数，但当时没有业务事务上下文，execute() 每次提交。本轮复用既有迁移版本系统并补充业务事务，未另建重复版本系统。

## 2. 问题与任务对应

| 评审编号 | 已确认问题 | 实施任务 |
| --- | --- | --- |
| R01 | Mastery 跨教师读取、写入及同学号混写 | M1、M2、M3 |
| R02 | logout 未携带旧 token，服务端 session 未撤销 | F1 |
| R03 | 切换账号后沿用旧查询缓存 | F2 |
| R04 | 异常逃出 Worker，后续任务积压 | Q4、Q7、Q8 |
| R05 | 文件保存前任务已 queued | Q1、Q2、Q3 |
| R06 | 无共享试卷的批量 ZIP 文件类别不符 | D1 |
| R07 | 后续 trace-only 报告未进入学情汇总 | D2 |
| R08 | 同名追加上传覆盖原文件 | S1 |
| R09 | incorrect/partially_correct 显示正确 | D3 |
| R10 | 已编辑题目仍从旧 artifacts 展示 | D4 |
| R11 | 状态非法返回 400，但任务已经入队 | Q5、Q6、Q10、Q9 |
| R12 | 相似卷重试后仍是 error，旧错误阻止下载 | G1、G2、G3 |
| R13 | 参考答案重新生成后页面不更新 | D5 |
| 优化 | 项目列表、批次轮询及汇总重复读取 | P1、P2、P3 |

## 3. 分阶段安排

| 阶段 | 交付内容 | 进入下一阶段的条件 |
| --- | --- | --- |
| 1：安全与可用性 | B0；F1→F2；M1→M2→M3；S1；Q1→Q2；Q4 | 会话/缓存隔离通过；Mastery 作用域与迁移验证完成；文件不覆盖；不完整任务不可领取；异常任务后队列继续 |
| 2：数据和状态正确性 | Q3、Q5→Q6→Q10→Q7、Q8、Q9；D1—D5 | 所有项目命令无部分提交；删除、取消、重试与并发通过；审题/评分/答案/历史快照正确 |
| 3：生成任务可靠性 | G1→G2→G3 | 生成已纳入持久化队列；重复请求、失败重试、重启恢复、Markdown/PDF 下载通过 |
| 4：性能与整体回归 | P1、P2、P3；完整验收 | SQL/请求数量达到目标；基准无功能回归；13 项问题的回归场景全部通过 |

优先开始 F1、Q4、S1 这些独立修复，同时推进 Q1 和 M1 的基础设计。M1—M3 是一个完整的安全交付单元，中间版本不得对外开放回退到裸学号的读写。

并行实施使用三条工作流，另由主 Agent 集成和审查：

- 前端负责人：F1/F2、D3/D5、P2，以及 D4 的前端配合。
- 任务与存储负责人：Q1—Q10、S1、D1、G1—G3、P3。
- Mastery 与数据负责人：M1—M3、D2；空闲后承担 P1。
- 同一个文件只由一个负责人编辑。db.py 的迁移统一排号和集成；AppContext、paper_projects.py、batch_service.py 的修改按依赖串行合并，不能按“可以并行”同时覆盖。

每完成 2—3 个小任务进行一次 focused tests 与 diff 审查；每阶段末做业务场景验收。文件数计入测试，任务超过约 5 个文件时继续拆分。M1/M2、Q5/Q6 等依赖任务可分提交，但在契约完整之前不单独部署。

## 4. 执行任务

下面的新增文件均为计划创建；相应命令在文件实现后才可执行。S 表示较小改动，M 表示跨数个文件的完整功能切片，不代表已经完成的工时估计。

### B0：固定验证基线与隔离环境（M，无依赖）

- 文件：新增 tools/run_isolated_platform_tests.py、tools/run_review_sandbox.py、docs/testing/system-optimization-baseline.md。
- 做法：pytest 包装器在导入 backend.main 之前设置临时 APP_DB_PATH、APP_STORAGE_ROOT、MASTERY_DB_PATH、WORKER_ENABLED=false，子进程结束后清理本轮目录。另提供仅绑定回环地址的浏览器场景启动器，播种合成教师/学生/项目并注入受控假模型，按命名场景驱动慢完成、立即完成、失败、批次进度；不修改生产路由。
- 验收：主库、Mastery、存储全部隔离，启动不访问真实模型；pytest 转发退出码，浏览器启动器提供地址、临时测试账号和明确停止方式；记录基线及复现步骤，不暴露真实 token、配置密钥或学生材料。
- 验证：python tools/run_isolated_platform_tests.py tests/platform/test_state_machine.py tests/platform/test_project_state_service.py。

### F1：修复退出与会话异步竞态（M，依赖 B0）

- 文件：frontend/src/stores/authStore.ts、frontend/src/api/client.ts、frontend/package.json；新增 frontend/tests/vite-ssr.mjs、frontend/tests/auth-session.test.mjs。
- 做法：退出显式传递捕获的旧 token；拦截器尊重显式 Authorization。用 authEpoch 约束 init/login/logout 的异步完成和 401 处理，旧请求不得修改新会话。新增 Node node:test + 已安装 Vite SSR 的 test:behavior 入口。
- 验收：退出请求带原 token，原 token 随后访问 /auth/me 得到 401；旧 /auth/me、旧登录及旧 401 不覆盖新账号；当前会话失效仍能正常退出。
- 验证：frontend 目录执行 npm run test:behavior 与 npm run build；后端调用真实 logout/me 验证撤销，使用临时测试账号。

### F2：账号切换时隔离 Query 缓存（M，依赖 F1）

- 文件：frontend/src/App.tsx、frontend/src/stores/authStore.ts；新增 frontend/src/stores/queryClient.ts、frontend/tests/query-cache.test.mjs。
- 做法：会话切换提交前和退出时取消查询、清空缓存；保持单一 QueryClient 导出，避免新旧实例混用。账号切换后即使 B 请求 403，也不展示 A 的旧敏感数据；同账号运行中权限撤销的通用缓存处理不在本任务内扩展。
- 验收：真实 QueryObserver 的 A 数据不会出现在 B 会话；A 的延迟响应不能重新写入；B 请求 403 时不显示 A 的报告。
- 验证：npm run test:behavior；npm run build；浏览器完成 A 查看报告→退出→B 登录→前进/后退场景。

### M1：Mastery 存储增加可信身份作用域（M，依赖 Q1）

- 文件：mastery_engine.py、backend/app_context.py；新增 tests/platform/test_mastery_scope.py。按 ADR-0007 更新两张业务表及迁移版本。
- 做法：student_mastery、evidence_chain 使用 owner_user_id/student_pk，更新所有 Store 读写及证据查询。保留公共 knowledge_graph；引擎业务规则与 API 类型一致，缺少可信作用域时拒绝访问平台数据。
- 验收：同学号和同 source_id 的两个 owner 完全隔离；无可信作用域时拒绝平台数据访问；整个合法批次在 Mastery 单库内提交，非法批次零写入。
- 验证：python tools/run_isolated_platform_tests.py tests/platform/test_mastery_scope.py tests/platform/test_schema_migrations.py；独立引擎已有测试另行回归。

### M2：所有 Mastery 入口授权与审计对齐（M，依赖 M1）

- 文件：backend/api/routers/mastery.py、backend/application/mastery_service.py、mastery_api.py、backend/app_context.py；新增 tests/platform/test_mastery_access_control.py。
- 做法：教师从登录态获取 owner，管理员必须明确目标 owner，学生由主库解析为 student_pk；整批预校验。exam 查询按 owner/source_type/source_id 限定；独立 HTTP/CLI 不得绕过平台数据授权。审计区分 actor 和 owner。
- 验收：匿名 401、教师跨归属读写拒绝、管理员明确作用域可用；任一非法记录使批次零写入；相同考试编号在两个 owner 下分别汇总。
- 验证：python tools/run_isolated_platform_tests.py tests/platform/test_mastery_access_control.py tests/platform/test_students_api.py tests/platform/test_student_state.py。

### M3：历史 Mastery 迁移与恢复演练（M，依赖 M1、M2）

- 文件：新增 tools/migrate_mastery_scope.py、tests/platform/test_mastery_scope_migration.py、docs/operations/mastery-scope-migration.md。
- 做法：实现只读 dry-run 清单、显式来源映射、影子库重放和隔离档案；默认不推断未知归属。切换、备份和回滚按照 ADR-0007。
- 验收：唯一/歧义/缺失三类样本符合预期；一题两知识点只更新两次，重复执行不重复导入，证据和新聚合可对账；在备份副本上验证恢复，保留切换后的新增数据。
- 验证：python tools/run_isolated_platform_tests.py tests/platform/test_mastery_scope_migration.py；在明确指定的数据库副本上执行 dry-run 与 integrity_check，生产切换另行执行维护步骤。

### S1：上传文件使用独立存储标识（S，依赖 B0）

- 文件：backend/infrastructure/storage.py、backend/application/paper_service.py、tests/platform/test_upload_and_storage_security.py。
- 做法：随机文件 ID 配合独占创建，original_name 只用于展示；追加上传保持追加语义。保留根目录约束，返回本次新建文件清单供失败清理使用。
- 验收：顺序/并发上传同名文件均为不同路径；旧 file_id 字节和元数据不变；路径约束及原有安全测试通过。
- 验证：python tools/run_isolated_platform_tests.py tests/platform/test_upload_and_storage_security.py tests/platform/test_paper_service_reference_images.py。

### Q1：增加真正的数据库事务（M，依赖 B0）

- 文件：backend/infrastructure/db.py、backend/infrastructure/repositories/analysis.py；新增 tests/platform/test_database_transactions.py；同步 tests/platform/test_schema_migrations.py。
- 做法：BEGIN IMMEDIATE、外层提交/回滚、嵌套 SAVEPOINT；事务内 execute 不自行提交。迁移现有领取和恢复中的直接 commit，保留现有 schema_version 序列，不引入重复迁移系统。
- 验收：第 N 次写入失败全部回滚；嵌套仓储不提前提交；两个独立连接竞争领取只有一个成功，迁移中断不会错误推进版本。
- 验证：python tools/run_isolated_platform_tests.py tests/platform/test_database_transactions.py tests/platform/test_schema_migrations.py tests/platform/test_job_worker_concurrency.py。

### Q2：完整准备后发布单个分析任务（M，依赖 Q1、S1）

- 文件：backend/application/analysis_service.py、backend/infrastructure/repositories/analysis.py、tests/platform/test_analysis_service.py。
- 做法：拆分输入准备与数据库发布。文件在事务外保存；job、文件记录、审计在同一事务提交。准备或发布失败仅处理本次新建文件，不影响既有文件。
- 验收：首个文件保存前和中间页保存时 Worker 均领取不到新任务；失败无 queued 残留；成功任务看到完整输入及审计。
- 验证：python tools/run_isolated_platform_tests.py tests/platform/test_analysis_service.py tests/platform/test_job_worker_concurrency.py；用事件屏障控制并发，不靠 sleep 碰概率。

### Q3：整批任务原子发布（M，依赖 Q2）

- 文件：backend/application/batch_service.py、backend/infrastructure/repositories/analysis.py（当前 BatchRepository 所在文件）、tests/platform/test_batch_service.py。
- 做法：复用 Q2 的准备/发布能力，准备全部学生输入后一次提交 batch、jobs、关联和审计；禁止在持有数据库写锁时解 ZIP 或写文件。
- 验收：第 N 个学生准备/发布失败无半批可消费任务；成功时 total、关联和任务数一致；重复引用共享文件不产生内容变化。
- 验证：python tools/run_isolated_platform_tests.py tests/platform/test_batch_service.py tests/platform/test_batches_api.py tests/platform/test_batch_zip_parser.py。

### Q4：隔离 Worker 异常（S，依赖 B0）

- 文件：backend/application/analysis_service.py、backend/application/job_worker.py、tests/platform/test_job_worker_concurrency.py。
- 做法：任务失败持久化不能被项目状态失败阻断；消费循环捕获异常并继续，数据库故障退避。保留可定位 job/project/attempt 的日志。
- 验收：缺失项目的任务不会终止线程；下一任务可完成；数据库短暂故障不造成忙循环且恢复后可继续处理。
- 验证：python tools/run_isolated_platform_tests.py tests/platform/test_job_worker_concurrency.py tests/platform/test_analysis_service.py。

### Q5：状态条件更新与审计原子性（M，依赖 Q1）

- 文件：backend/application/project_state_service.py、backend/infrastructure/repositories/paper.py、tests/platform/test_project_state_service.py；新增 tests/platform/test_project_state_concurrency.py。
- 做法：transition 读取、校验、按预期状态更新和审计处于一个事务；命令调用方传入预检时的 expected_status，事务内实际状态不匹配即冲突。普通无效转换仍沿用现有错误契约。
- 验收：状态或审计任一写失败一起回滚；两个连接提交相同转换只有一个成功；仍只有 ProjectStateService 调用私有状态写入。
- 验证：python tools/run_isolated_platform_tests.py tests/platform/test_state_machine.py tests/platform/test_project_state_service.py tests/platform/test_project_state_concurrency.py。

### Q6：项目提交与重试使用统一命令（M，依赖 Q2、Q5）

- 文件：新增 backend/application/project_command_service.py、tests/platform/test_project_commands.py；修改 backend/api/routers/paper_projects.py、backend/app_context.py、backend/domain/state_machine.py。
- 做法：抽题、参考答案生成、学生分析的前置校验、状态和任务入队归于命令服务。文件准备前取得 expected_status，提交时校验其未变化。按操作类型定义 error 恢复；review_recognition/review_scores 继续提交答卷的允许边与前端保持一致。先提供项目重试命令，既有入口在 Q10 接入。
- 验收：非法请求 400 且零文件/任务/状态副作用；并发命令只有一个入队，另一方明确冲突；失败阶段重试只在材料充分时入队，项目状态同步。
- 验证：python tools/run_isolated_platform_tests.py tests/platform/test_project_commands.py tests/platform/test_reference_answer_stage.py tests/platform/test_state_machine.py。

### Q10：既有重试 API 接入项目命令（S，依赖 Q6）

- 文件：backend/api/routers/analysis.py、backend/application/analysis_service.py；新增 tests/platform/test_project_retry_api.py。
- 做法：重试入口按是否关联项目分派：项目任务调用 AppContext 中的命令服务，普通任务沿用 AnalysisService 分支。AnalysisService 的普通重试方法拒绝项目任务绕过命令直接重排。
- 验收：真实 /analysis/jobs/<id>/retry 正确协调项目状态；普通分析任务重试保持可用；缺失项目、非法阶段和材料不足均不入队。
- 验证：python tools/run_isolated_platform_tests.py tests/platform/test_project_retry_api.py tests/platform/test_analysis_service.py tests/platform/test_project_commands.py。

### Q7：删除项目与关联任务保持一致（M，依赖 Q5、Q10）

- 文件：backend/application/paper_service.py、backend/infrastructure/repositories/paper.py、backend/api/routers/paper_projects.py；新增 tests/platform/test_project_deletion_jobs.py。
- 做法：同事务检查 running、取消 queued 和删除工作区；路由将活动任务业务异常映射为 409。旧任务重试经 Q10 前置校验，缺失项目不可重试；保留原报告/approved 快照的物理数据，不依赖未验证的外键级联。
- 验收：删除和领取竞争时不会产生孤儿 running；queued 被取消且不再领取；已删除项目重试被拒绝，原分析结果和快照行内容不变。删除后关联历史入口沿用现有可见性，不额外承诺仍能从项目页面浏览。
- 验证：python tools/run_isolated_platform_tests.py tests/platform/test_project_deletion_jobs.py tests/platform/test_student_state.py tests/platform/test_project_student_runs.py。

### Q8：Worker 消费所有权与安全关闭（M，依赖 Q4）

该工作包分成以下两项，全部完成后才能发布新的启动恢复行为。

#### Q8a：消费进程排他锁与连接关闭（M，依赖 Q4）

- 文件：新增 backend/infrastructure/worker_ownership.py；修改 backend/application/job_worker.py、backend/app_context.py、tests/platform/test_job_worker_concurrency.py。
- 做法：消费进程按数据库绝对路径持有 OS 排他锁，拿到锁才调用恢复入口；stop 超时保留活线程和锁，禁止重复 start，线程结束后才关闭主库与 Mastery 数据库。
- 验收：第二进程不能回收第一进程在跑的任务；停止超时不关闭在用连接；Windows 与部署系统的锁、崩溃释放分别验证。
- 验证：python tools/run_isolated_platform_tests.py tests/platform/test_job_worker_concurrency.py；增加真实子进程竞争与停止超时场景。

#### Q8b：中断任务标记与显式重试（M，依赖 Q8a、Q5、Q10）

- 文件：backend/application/analysis_service.py、backend/infrastructure/repositories/analysis.py；新增 tests/platform/test_interrupted_jobs.py。
- 做法：拥有消费权后把遗留 running 标为 failed/WORKER_INTERRUPTED，在事务内协调存在的项目；缺失项目保留明确原因。材料充分时由显式重试命令重新入队，不再在启动时把全部 running 自动改 queued。
- 验收：启动本身不调用真实模型；中断任务及项目状态可追踪、合法任务可重试；缺失项目不阻断其余任务恢复。
- 验证：python tools/run_isolated_platform_tests.py tests/platform/test_interrupted_jobs.py tests/platform/test_project_retry_api.py tests/platform/test_job_worker_concurrency.py。

### Q9：取消、重试和结果按执行次数校验（M，依赖 Q1、Q5、Q10、Q8）

- 文件：backend/application/analysis_service.py、backend/infrastructure/repositories/analysis.py；新增 tests/platform/test_job_attempt_fencing.py。
- 做法：claim 返回递增的 attempt_count；结果、项目状态、计数、审计和终态在一个事务内确认仍为当前 running attempt。取消只对 queued 条件更新成功的记录生效，已领取的任务不计入取消数量；重试也使用条件更新。
- 验收：旧 attempt 迟到结果不能覆盖新结果；取消与领取竞争只允许一方成功；同一成功执行重入不重复计数。
- 验证：python tools/run_isolated_platform_tests.py tests/platform/test_job_attempt_fencing.py tests/platform/test_analysis_service.py tests/platform/test_job_worker_concurrency.py。

### D1：修复批量输入模式（S，依赖 B0，与 Q3 串行修改）

- 文件：backend/application/batch_service.py、tests/platform/test_batch_service.py。
- 做法：按 effective_mode 映射文件类别，同卷模式使用 combined_files；复用真实 DemoService 输入校验。
- 验收：无 _shared 的 ZIP 正常进入分析；共享试卷/参考答案模式正常；manifest 和显式模式组合不生成矛盾输入。
- 验证：python tools/run_isolated_platform_tests.py tests/platform/test_batch_service.py tests/platform/test_batch_zip_parser.py tests/platform/test_batches_api.py。

### D2：按报告汇总学情并更新旧快照（M，依赖 B0）

- 文件：backend/application/student_state_service.py、tests/platform/test_student_state.py；新增 tools/rebuild_student_snapshots.py、tests/platform/test_student_snapshot_refresh.py。
- 做法：每份报告独立选取 profile/trace 样本再合并；保留按项目选最新 approved run 的规则、技能别名和权重。升级 SOURCE_VERSION，并在读取旧版本时受控刷新；工具提供显式范围的 dry-run/重建。
- 验收：两份 trace-only、profile+trace 混合均保留后续知识点和错误证据；未审核/同项目旧 run 不重复计入；现存旧快照在无新增考试时也能更新，源报告保持原样。
- 验证：python tools/run_isolated_platform_tests.py tests/platform/test_student_state.py tests/platform/test_student_snapshot_refresh.py tests/platform/test_student_timeline.py。

### D3：报告状态明确映射（S，依赖 F1 的测试入口）

- 文件：frontend/src/components/report/normalizeAnalysisReport.ts；新增 frontend/tests/report-normalizer.test.mjs。
- 做法：使用明确状态枚举映射，保持布尔判定和得分推导的既有优先级；未知值显示未知，不凭子串误判。
- 验收：incorrect、partially_correct、部分正确、不正确输出正确分类；布尔和分数兼容保持；原始报告 JSON 无需改写。
- 验证：npm run test:behavior；npm run build；回归 tests/platform/test_frontend_report_view.py。

### D4：审查题目统一以数据库为准（M，依赖 Q5）

- 文件：backend/application/paper_service.py、backend/application/paper_project_artifacts.py、backend/api/routers/paper_projects.py、frontend/src/pages/QuestionReview.tsx；新增 tests/platform/test_review_question_consistency.py。
- 做法：/review 与 /mineru-review 复用同一业务审查构建器，已入库题目使用 DB 正文、raw 扩展字段及图片关联；原始 artifacts 留作提取证据。保存后失效题目审查缓存；答案 source 语义保留。
- 验收：修改→确认→离开→返回得到同一新题干；选项、子题、图片、页码、答案来源均不丢失；DB 已有完整数据时原始 artifacts 缺失不阻塞业务审查。
- 验证：python tools/run_isolated_platform_tests.py tests/platform/test_review_question_consistency.py tests/platform/test_frontend_question_review.py tests/platform/test_reference_answer_repository.py；npm run build；浏览器验证编辑回显。

### D5：参考答案生成后自动刷新（S，依赖 F2、Q6）

- 文件：frontend/src/pages/AnswerReview.tsx；新增 frontend/tests/browser/answer-review.md。
- 做法：生成期间跟踪项目，完成后失效 review；处理首次刷新前已完成、慢完成和失败。仅请求提交成功不等于已取得新答案。
- 验收：无需离页/刷新即可见新答案；失败有明确提示并能再次操作；离页停止轮询，不保留过期按钮状态。
- 验证：npm run build；回归 tests/platform/test_frontend_answer_review.py；B0 场景启动器分别运行 answers-slow、answers-fast、answers-failed，浏览器点击重新生成，保存截图与 Network 记录。

### G1：持久化相似卷任务（M，依赖 Q1、Q7）

- 文件：backend/infrastructure/db.py、backend/infrastructure/repositories/paper.py；新增 backend/infrastructure/repositories/generation.py、tests/platform/test_generation_repository.py。
- 做法：新增 paper_generation_jobs 与“同项目至多一个活动生成任务”的部分唯一索引；领取、重试、取消具备状态/attempt 条件。项目删除同时检查和处理生成任务。
- 验收：新库、旧库迁移均通过且版本只推进一次；并发重复生成最多一条活动任务；生成任务不写入分析表，不绕过 running 删除限制。
- 验证：python tools/run_isolated_platform_tests.py tests/platform/test_generation_repository.py tests/platform/test_schema_migrations.py tests/platform/test_project_deletion_jobs.py。

### G2：生成快照、重试与产物发布（M，依赖 G1、Q5、Q9）

- 文件：backend/application/exam_generation_service.py；新增 backend/application/paper_generation_service.py、tests/platform/test_generation_execution.py。
- 做法：保存任务输入快照；按 job/attempt 独立目录生成；当前 attempt 成功才更新可下载路径、清除旧错误、迁移到 paper_ready。失败重试核对原操作及项目材料，不吞非法状态。保持 pipeline 调用契约和现有 PDF 刷新规则。
- 验收：失败→重试成功可以下载且旧错误清除；旧 attempt 无法发布/覆盖文件；Markdown 成功、PDF 缺失可后续刷新，新旧产物不会混配。
- 验证：python tools/run_isolated_platform_tests.py tests/platform/test_generation_execution.py tests/platform/test_generated_paper_pdf_refresh.py；随后执行 tests/exam_generator/test_pdf_export.py（需要浏览器与 KaTeX 环境）。

### G3：路由提交生成任务，Worker 统一执行（M，依赖 G2、Q8）

- 文件：backend/application/job_worker.py、backend/app_context.py、backend/api/routers/paper_projects.py；新增 tests/platform/test_generation_jobs.py。
- 做法：AppContext 装配生成服务；路由鉴权后提交任务并返回 job_id，删除路由中的 daemon 线程启动。既有 Worker 交替尝试两类队列；已在途重复请求返回当前 job_id，复用现有查询和下载接口。
- 验收：两队列持续有任务时都可推进；重启将中断生成标为失败，显式重试可恢复且重复请求不重复生成；学生历史、学情、学生数量及批次统计不受生成任务影响。
- 验证：python tools/run_isolated_platform_tests.py tests/platform/test_generation_jobs.py tests/platform/test_project_student_runs.py tests/platform/test_student_state.py tests/platform/test_job_worker_concurrency.py；完整生成/重试/下载浏览器场景。

### P1：项目列表与授权使用轻量查询（M，依赖功能回归通过）

- 文件：backend/infrastructure/repositories/paper.py、backend/application/paper_service.py、backend/api/deps.py；新增 tests/platform/test_project_query_counts.py。
- 做法：列表用分组计数取得题目和答案数量，避免读取整份 JSON；权限查询只取 ID/owner/必要状态，并在请求内复用。不要把两张明细表直接相乘连接后 COUNT。
- 验收：50/200 个项目的业务 SQL 次数保持常数，目标不超过 3 次（不计认证查询）；题目/答案数正确；优化后越权仍被拒绝。
- 验证：python tools/run_isolated_platform_tests.py tests/platform/test_project_query_counts.py tests/platform/test_project_access_control.py；记录固定数据集下 SQL 数、响应字节和延迟分布。

### P2：批次页面仅轮询活动批次（S，依赖 F2，后端无接口前置改动）

- 文件：frontend/src/pages/TaskCenter.tsx；新增 frontend/tests/browser/task-center.md。
- 做法：首载保留现有详情获取，随后仅轮询 queued/running；重试/取消仅刷新对应批次，单个失败不影响其他批次。列表挂载/显式刷新时更新。
- 验收：20 批次中 18 个终态、2 个活动，稳定每轮最多 2 次进度请求；重试恢复轮询、离页停止；首载仍可能 21 次，不宣称已消除首载请求。
- 验证：npm run build；B0 启动器的 batches-mixed 场景播种 18 个终态、2 个活动批次，浏览器记录请求数量、响应字节、时间和失败恢复。若首载仍成为瓶颈，再独立提出列表聚合摘要接口，不提前扩 API。

### P3：批量报告汇总批量读取（S，依赖 Q3）

- 文件：backend/application/batch_service.py、backend/infrastructure/repositories/analysis.py、tests/platform/test_batch_service.py。
- 做法：以 batch 关联批量取得合法成功任务和结果，替代逐任务 get_report；保持当前权限和结果归一化契约。
- 验收：汇总业务 SQL 次数不随学生数增长，目标不超过 3 次；失败/取消/无结果任务处理不变；汇总输出与原有成功样本一致。
- 验证：python tools/run_isolated_platform_tests.py tests/platform/test_batch_service.py tests/platform/test_batches_api.py；比较 10/100/500 个任务的数据集，不引入真实模型调用。

## 5. 依赖与实施顺序

关键依赖链如下，其他独立任务参照各自条目：

```text
B0 → F1 → F2 → D5/P2；F1 → D3
B0 → Q1 → M1 → M2 → M3
B0 → S1，Q1 + S1 → Q2 → Q3 → P3
Q1 → Q5，Q2 + Q5 → Q6 → Q10 → Q7 → G1
B0 → Q4 → Q8a，Q8a + Q5 + Q10 → Q8b
Q1 + Q5 + Q10 + Q8 → Q9
G1 + Q5 + Q9 → G2，G2 + Q8 → G3
Q5 → D4；F2 + Q6 → D5；B0 → D1/D2
P1 在业务正确性回归后执行。
```

表中依赖是最低前置条件，不能覆盖正文对共享文件串行修改的要求。阶段 1/2 的小修复可以提早合并，通过对应检查后逐项交付；数据库契约改动必须与消费者在同一可运行版本集成。

## 6. 验证方式与测试命令

规划阶段已有两组后端定向测试分别 21/15 项通过，前端29项静态测试和 TypeScript 检查通过。实施后使用隔离数据库重新验证；实际结果和剩余限制以[实施与验证记录](../testing/system-optimization-baseline.md)为准。

后续实现每项修复先固化其失败场景，再修改最小实现，最后运行相关回归。新增测试应验证行为，不只搜索源码字符串。

- 后端：B0 包装器负责临时库和进程退出码；并发测试使用两个独立 DB 连接及事件屏障。
- 前端：已实际验证 Node node:test + 已安装 Vite SSR 可加载真实 TS 模块；测试夹具关闭监听/watch，独立模块图，使用真实 axios adapter/QueryObserver，并释放 Vite/localStorage。无新增测试依赖。
- UI：答案生成、审题回显、账号切换、任务轮询在真实浏览器执行，记录截图和请求轨迹；使用受控假模型结果，避免产生真实推理费用。
- 构建：所有前端任务均运行 frontend 目录的 npm run build；静态测试只是补充。

完成相关任务后，统一执行：

```powershell
# 在项目根目录；此包装器由 B0 新增。
python tools/run_isolated_platform_tests.py tests/platform
python tools/run_isolated_platform_tests.py tests/exam_generator/test_pipeline_and_agents.py tests/exam_generator/test_pdf_export.py

# 在 frontend 目录；test:behavior 由 F1 新增。
npm run test:behavior
npm run build
```

浏览器场景先构建 frontend，再回项目根目录运行 B0 新增入口，例如：

```powershell
python tools/run_review_sandbox.py --scenario answers-slow --port 8021
```

访问 http://127.0.0.1:8021，使用启动器输出的临时合成账号；场景说明规定点击动作和预期状态。answers-fast、answers-failed、batches-mixed 使用同一参数入口。仅监听回环地址；端口被占用则退出，不终止其他进程。Ctrl+C 后停止假任务、关闭数据库并清理本轮临时目录。场景记录保存于明确指定的验证目录。

PDF 检查需先确认本地 KaTeX、Edge/Chrome 或 PDF_BROWSER_PATH；只有环境不具备时记录未验证项，不能把跳过当作通过。全量 pytest 在确认独立脚本和模型依赖都使用隔离配置后再执行。

## 7. 历史数据与切换

1. 固定代码快照与现有改动，停止全部写入者，成套备份 app.db、mastery.db、存储及所需配置版本；SQLite 使用一致性 backup，不能只复制正在写入的 .db 主文件。
2. 在备份副本上执行迁移、integrity_check、授权和业务回归。未知归属 Mastery 证据保留隔离，禁止猜测分配。
3. D2 修复后重建旧 SOURCE_VERSION 快照；保留 approved 原报告、每项目最新审核规则以及可审计的重建范围。
4. 同路径文件冲突形成只读清单；有备份则恢复为新唯一文件并核对关联，没有备份只能重传。数据库元信息不能恢复已覆盖字节，不能把新文件内容冒充旧材料。
5. 对历史孤儿 running/queued、error 项目和生成中项目列清单。只有取得消费所有权且确认材料、任务阶段、执行次数后才能恢复；不批量直接 UPDATE status，不自动重跑所有收费模型任务。
6. 切换后执行登录/退出、A/B 隔离、上传→审题→答案→学生分析→审核→学情→相似卷下载的完整场景。
7. 回滚先暂停写入并保留新增数据，再恢复对应代码与库版本；保留安全隔离，不能通过回退重新开放已知越权入口。

部署形态若超出“一库一个消费进程”，先调整 Q8 的契约再部署。本方案不假定每个 WSGI 进程都能开启 Worker。

仍需单独评估的范围：Mastery 两库审计的可靠补写和客户端超时重放。它们不属于本轮 13 项已确认问题，本轮身份隔离不承诺修复跨库提交；后续若实施，应设计持久化幂等登记和待补写标记，不能只增加重试或把日志告警当作完成。

## 8. 方案采用的工程原则

- KISS/YAGNI：继续使用 SQLite 与已有 Worker；生成仅增加专用表及执行服务，不建设通用任务平台。
- SRP：router 处理 HTTP 与授权，命令服务负责事务内业务编排，生成服务负责快照及产物发布。
- DRY：复用任务输入准备、状态写入、审查构建器和报告归一化；前端只维护一个查询客户端。
- 可维护性：先锁定可触发行为，再渐进改变存储和状态契约；生产数据修复与纯代码发布分开验证。

## 9. 完成定义

- 13 项问题均有对应行为用例并通过；新增事务/并发/迁移用例覆盖故障路径。
- 三条并行工作流完成集成审查，无共享文件覆盖、无绕过 ProjectStateService 的状态写入。
- 历史数据迁移、隔离、不可恢复和未验证项目均有记录；备份恢复已在副本演练。
- 前端构建、后端平台回归、生成/PDF 回归及必要浏览器场景通过。
- 性能报告记录数据集、SQL/HTTP 次数、响应体与延迟测量，不用未经测量的百分比宣称收益。

## 10. 本次方案验证记录

已按三条并行工作流实施，主 Agent 集成项目命令、状态、审查和 API。使用 CodeGraph 复用符号上下文；索引未覆盖的新仓储和文档通过定点本地读取补齐。修复以失败用例、事务故障注入、两个 SQLite 连接竞争和真实 Edge 操作为依据。

实际文件映射、性能测量、数据恢复限制和验证命令见[实施与验证记录](../testing/system-optimization-baseline.md)。生产历史数据迁移没有在本轮执行，真实模型质量不属于假模型回归能够证明的内容。
