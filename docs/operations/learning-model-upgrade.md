# 学情建模升级、试点与恢复

2026-09-14。实现与合成数据验证完成后，真实数据切换仍应按本文单独验收。本文命令中的路径和 owner ID 是示例，不代表已经执行生产迁移。

## 新增行为

- 数学答案比较保留括号、幂、分式、根式与单位；不能安全判断时返回 unknown。
- 参考答案以 `(project_id, question_id, sub_question_id)` 唯一标识，审核绑定题目和答案内容的 manifest。改变内容使旧审核失效。
- `missing`、`ungradable`、`review_required` 评分候选不作为学情观测。人工裁决保留 `automatic_candidate`，写入服务器签发的 `manual_review` 审核凭据。
- 主库保存不可变 `approved_report_revisions` 正文、任务输入、发生时间和审核时间；主库与 Mastery 库仍独立。
- v3 每个考试、每个知识点先汇总得分，再按考试等权汇总。画像估计单独显示，不充当实测分值；置信度与不确定性尚未校准，保持 null。
- Mastery v2 使用稳定事件 ID、修订 CAS、整批提交边界和确定性重放。读取支持 `as_of` 与 `data_version`，不会把未来证据带入历史查询。

## 配置与试点范围

初始兼容默认值：`STUDENT_STATE_MODEL=student_state_v2`、`MASTERY_EVENT_LEDGER_ENABLED=false`、`REQUIRE_REFERENCE_MANIFEST=false`。新前端无论开关值如何都会提交审核 manifest；关闭必填约束仅用于旧客户端升级窗口。

```text
STUDENT_STATE_MODEL=student_state_v3
STUDENT_STATE_V3_OWNER_IDS=2,3
REQUIRE_REFERENCE_MANIFEST=true
MASTERY_EVENT_LEDGER_ENABLED=true
MASTERY_DB_PATH=D:/backups/reviewed/mastery-events-shadow.db
```

`STUDENT_STATE_V3_OWNER_IDS` 是教师用户 ID 白名单；留空表示所配置实例的所有教师，首次试点应显式指定。主库快照响应提供 `source_version`、`evidence.model_version/config_hash/source_hash/data_version`；Mastery 模式可从引擎信息接口核对。时间线同时保留 `timeline_schema_version` 与实际模型 `source_version`。

不要在旧 Mastery 历史尚未迁入事件账本时直接开启账本，否则历史数据不会自动成为新模型输入。CLI/temporal 的事件 ID 必须来自稳定业务身份；修改已有作答使用新 revision 和 expected_revision，真实重做使用新的 event_id。

## 主库只读审计与影子对比

维护窗口内暂停写入，使用 SQLite backup 制作配套主库/Mastery 备份，记录代码版本、配置、文件 SHA-256，核对 WAL 状态和 `integrity_check`。保留原库与文件存储。

```powershell
python tools/audit_learning_evidence.py --db D:/backups/reviewed/app.db --owner-user-id 2 --student-id S001
python tools/rebuild_student_snapshots.py --app-db D:/backups/reviewed/app.db --owner-user-id 2 --student-id S001 --model-version student_state_v2
python tools/rebuild_student_snapshots.py --app-db D:/backups/reviewed/app.db --owner-user-id 2 --student-id S001 --model-version student_state_v3
```

以上默认只读，不启动 Flask、worker 或模型服务。输出包括原/目标摘要、来源摘要、排除原因、未冻结旧报告数。旧 schema 没有修订正文时允许只读诊断，但明确标识 `legacy_unfrozen`，不得把当前可见报告当成历史时刻的原始版本用于训练。

复制并核验影子主库后，可对显式白名单学生运行：

```powershell
python tools/rebuild_student_snapshots.py --app-db D:/backups/reviewed/app-shadow.db --owner-user-id 2 --student-id S001 --model-version student_state_v3 --apply
```

`--apply` 重新读取当前来源，在同一事务中校验范围、计算并发布；不会把之前预览的旧 JSON 直接写入。模型、配置或来源改变均触发重建。审计疑似评分错误只列清单；教师重新审核后生成新修订，不批量覆盖历史成绩。

## Mastery 事件影子迁移

先按 [身份迁移说明](mastery-scope-migration.md) 核验历史 owner/student_pk，无法证明归属的记录保持隔离。事件迁移不猜测同题多技能行是否属于一次作答，每条旧技能行保持一对一来源。

```powershell
python tools/migrate_mastery_events.py --source-db D:/backups/reviewed/mastery-scoped.db --app-db D:/backups/reviewed/app.db --actor-user-id 1
python tools/migrate_mastery_events.py --source-db D:/backups/reviewed/mastery-scoped.db --app-db D:/backups/reviewed/app.db --actor-user-id 1 --output-db D:/backups/reviewed/mastery-events-shadow.db --apply
```

迁移只写显式影子文件，拒绝覆盖源库；重复执行不重复计分。验证行数、来源 hash、投影与事件账本、完整性和恢复后新增事件后，再在停写窗口切换路径。

事件来源追溯、整批版本、跨库镜像边界和完整恢复演练详见 [Mastery 事件账本运行说明](mastery-event-ledger.md)。

## 回退与恢复

一名学生已经产生 v3 快照后，将配置切回 v2 不会重新启用旧聚合。系统保留最近核验的 v3 快照并返回 `evidence.model_status=paused`；新审核正文仍进入修订表，前端说明学情更新暂停。修复后启用 v3，由新 data_version 触发重放。重建工具拒绝把已有 v3 快照写回 v2；v2 只允许影子对照。

某个 Mastery owner 已有事件账本后，旧 scoped v1 写入口拒绝继续写其旧表。恢复时保留切换后的新事件和修订，在新的恢复副本中重放；不能用切换前备份覆盖新证据，也不能重新开放无作用域入口。

## 验收范围

[实施验证记录](../testing/learning-model-implementation.md) 记录合成回归、API 事务与浏览器场景。当前提供确定性修复和离线评估工具；真实数据上的预测提升尚未证明，BKT 候选未启用。相关数据与评测限制见 [离线评估说明](../testing/learning-model-evaluation.md)。
