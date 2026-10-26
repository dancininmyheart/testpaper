# ADR-0008：任务发布、项目状态与 Worker 生命周期的一致性

状态：Accepted（代码与隔离环境验证已完成）

日期：2026-09-14

关联：[优化实施方案](../plans/system-optimization-2026-09-14.md)、[ADR-0005](0005-async-job-worker.md)、[ADR-0006](0006-project-state-machine-seam.md)

## 背景

优化前，Database.execute() 每次提交，with_lock() 只是 RLock。任务可在上传文件保存前被领取，项目状态与任务创建、审计分开提交。异常分支中的状态迁移还可能抛出异常并终止 Worker。相似卷由路由另起 daemon 线程，缺少可恢复的任务记录。实施证据与限制见[验证记录](../testing/system-optimization-baseline.md)。

## 决策

### 1. 真正的事务边界

增加 Database.transaction()：BEGIN IMMEDIATE 后持有现有连接锁，最外层提交或回滚，嵌套调用用 SAVEPOINT。事务中的 execute() 不自动提交；领取、恢复等直接 conn.commit() 的路径纳入相同机制。事务内不执行文件 I/O、模型调用或 PDF 渲染。

新增任务先以唯一文件标识准备全部文件和不可变输入，再用短事务提交 job、文件描述、关联记录和审计。批量请求先准备整批输入，再一次发布 batch/jobs/关联，失败不留下可消费的半批任务。崩溃留下的未引用文件通过独立清单核验后处理，不扫描删除正在运行的上传目录。

### 2. 项目命令与状态统一提交

保留 ProjectStateService.transition() 为状态写入唯一入口，内部使用 WHERE project_id=? AND status=? 条件更新，并检查受影响行数。项目命令在文件准备前取得 expected_status，事务内先比较实际状态再验证转换；两个并发请求基于同一预期状态时才能明确区分竞争冲突和普通非法操作。状态、审计、任务入队同事务提交。

已有无效状态请求保持 INVALID_TRANSITION/400，竞争导致的预期状态失效返回 409。重复的在途生成请求返回现有 job_id；不能通过吞掉所有 InvalidProjectTransition 实现幂等。

普通新操作、指定失败任务重试和恢复到准备阶段分开校验。error 恢复仅开放已记录失败阶段所需的边，并验证题目/答案/文件；不开放任意跳转。审查状态允许继续提交学生答卷时，状态矩阵和前端契约必须一起更新。

### 3. 删除与旧任务

在同一事务中检查活动任务：存在 running 时返回 409；仅有 queued 时取消它们并删除项目工作区。已删除项目的任务不得重试。分析结果与已审核快照不被物理删除；项目删除后关联历史入口沿用现有查询行为，不承诺仍能通过项目页面访问，若要求保持可浏览则另行设计软删除或报告元信息快照。新增生成任务也纳入活动任务检查。历史孤儿任务标为不可重试的失败/取消并保留原因。

### 4. 消费所有权与结果提交

- 每次任务异常都要尝试记录失败；项目状态更新失败不应终止消费线程。数据库暂时不可用时退避并记录错误。
- 以数据库绝对路径为键，Worker 消费进程取得 OS 排他锁后才能处理历史 running；将遗留执行标为 failed，错误码/原因 WORKER_INTERRUPTED，并协调相关项目状态，不自动重新调用模型。材料充分时由显式重试命令入队。多个线程共享一个消费进程，不增加心跳租约、外部队列或分布式调度。
- stop 超时保留活线程及所有权，禁止重叠 start；AppContext 在所有消费线程停止前不能关闭数据库，正常停止后关闭主库和 Mastery 连接。
- claim 递增 attempt_count。写入结果、项目状态、计数、审计和任务终态之前，在同一事务检查 status='running' 且 attempt_count 匹配。旧执行不得先写结果，再靠终态条件更新补救。
- 本轮保留仅取消 queued 的契约，使用 WHERE status='queued' 并按实际更新行数返回结果。已领取任务不算取消成功，不能在执行未结束时先改为 canceled 绕过删除的 running 检查；运行中主动取消另行设计。

### 5. 相似卷使用专用持久化队列

新增 paper_generation_jobs，包含 job_id、project_id、created_by、status、payload_json、attempt_count、error_message、时间戳。payload 保存题目、答案及生成选项快照，不保存凭据。通过部分唯一索引保证每个项目至多一个 queued/running 生成任务。

复用现有 JobWorker 的执行线程，交替优先尝试分析与生成队列，首选为空再尝试另一队列。生成任务不插入 analysis_jobs/analysis_results，不虚构 student_id，不进入学生或批次统计。

生成产物放在 generated_exams/<project_id>/<job_id>/attempt_<n>/；当前有效执行成功后才事务化发布路径、清除错误并进入 paper_ready。文件路径须受 LocalFileStorage 根目录约束。Markdown 成功而 PDF 尚缺失仍可发布，继续使用现有 PDF 刷新机制；不能把旧 PDF 配给新 Markdown。

PDF 刷新在同目录生成独立临时 PDF/HTML，渲染完整后原子替换，并按当前 Markdown 路径条件发布。并发下载不能读到另一个渲染过程的半成品，渲染失败保留原完整 PDF。

保留既有 ExamGenerationPipeline(config, api_key, base_url, max_workers).run(questions, host_url) 契约。路由只鉴权、提交命令和返回 job_id，服务通过 AppContext 装配。

## 取舍

保留 SQLite 与进程内线程可控制改动范围。专用生成表避免修改所有学生结果查询，也不需要通用任务总线。代价是需要显式维护两类队列的公平调度与共同生命周期。

本轮明确单数据库一个消费进程。若未来要多进程消费者，再单独设计租约和心跳；不能移除排他锁后继续使用“恢复所有 running”的逻辑。

## 验收

- 文件准备中 Worker 领取不到新任务；中途失败时任务、关联、状态、审计全部不发布。
- 两个独立数据库连接竞争领取、提交命令或删除，只有合法的一方成功；仅验证一个 RLock 不算完成。
- 缺失项目不杀死 Worker；停止超时不关闭连接；旧 attempt/已取消任务不能修改结果或项目。
- 相似卷重启后可追踪恢复，重复请求只对应一个活动任务；成功重试可以下载，学生报告及统计不受影响。
