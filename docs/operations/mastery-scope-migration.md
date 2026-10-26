# Mastery 所属教师隔离：备份、迁移与恢复

本操作用于 ADR-0007。执行者必须能核验学生材料和归属，且具有本地数据库管理权限。不要直接对运行中的 `mastery.db` 执行迁移；本文中的路径均须替换为本次维护创建的备份和影子库路径。

## 应用行为和接口

- 应用升级将旧两表保留为 `legacy_student_mastery`、`legacy_evidence_chain`，新表只保存明确的 `owner_user_id/student_pk`。旧数据不会自动分给默认教师，正常 API 不读取 legacy 表。
- 教师作用域来自登录态。管理员读取时必须用 `?owner_user_id=...`，写入时在 JSON 顶层指定 `owner_user_id`。`student_id` 仍是对外学号，内部主键由学生仓储解析；外部传入内部身份仍会校验。
- 一批记录全部授权、验证后，在 Mastery 单库事务内提交。任何记录非法都不会留下部分掌握度或证据。
- 主库事件/审计和独立库不是跨库事务。`audit_recorded: false` 表示 Mastery 已提交但主库审计失败，此时不要自动重发。这不是请求幂等保证；响应超时后的重复提交和崩溃后审计补写仍需另行处理。
- 独立 `mastery_api.py` HTTP 服务停止开放数据，必须使用 Flask 认证入口。低层查询服务要求显式 owner；独立引擎 CLI 要求 `--db` 和管理员控制的 `--scope-map`，禁止把上传文件或请求参数当作可信映射。
- Flask `/api/demo/temporal/run` 复用已认证的 `MasteryService`，请求中的 `db_path` 不参与打开数据库。独立 `demo/http_app.py` 的同名路由返回 403；无调用上下文的 `LegacyDemoApiService.run_temporal` 明确拒绝。Python `run_temporal_demo` 只接受调用方已绑定 owner 的 store 和可信 student_pk。
- 普通 `DemoService`/`agent_harness` 分析并不自动写入 Mastery；现有工作流的 `ingest_mastery_events` 阶段只统计结果中的事件。报告生成成功不能视为 Mastery 已更新。需要持久化时调用已授权的 Mastery 接口，本次不增加 AI 分析自动入库路径。

## 1. 创建一致的备份

1. 暂停 Flask 写请求、全部 Worker、独立引擎和任何直接写入两库的脚本，确认在途任务结束。
2. 使用 SQLite backup API 分别备份主库和 Mastery 库。保持停写直到两份备份完成；不能只复制处于 WAL 模式的 `.db` 文件。
3. 记录应用版本、两份备份的 SHA-256、文件大小和存储目录备份位置。备份应没有活动 `-wal`，并通过 `PRAGMA integrity_check`。
4. 不删除现有数据库或 `outputs/platform`。备份中的学生数据和映射材料按原数据权限保存。

## 2. 人工核验归属并制作映射

工具只接受管理员已审查的逐证据映射，不根据当前学号唯一、旧 `mastery_events.created_by` 或考试编号推断归属。每条旧 evidence id 对应一个知识点，需要分别核验。

```json
{
  "backup_id": "源 Mastery 备份文件的 SHA-256",
  "mappings": [
    {
      "evidence_id": 17,
      "owner_user_id": 2,
      "student_pk": 42,
      "proof": {
        "kind": "manual_review",
        "reviewed_by": 1,
        "reviewed_at": "2026-09-14T10:00:00+08:00",
        "basis": "通过原始答卷、分班名册和审查记录确认本条证据的所属学生",
        "evidence_refs": ["答卷存档标识及校验和", "审查记录标识"]
      }
    }
  ]
}
```

`reviewed_by` 必须对应备份主库中的管理员；`student_pk/owner_user_id/student_id` 必须匹配学生记录。来源引用只作为审查凭据保存，工具不会读取引用指向的任意文件。工具验证映射结构和身份一致性，无法替代人工验证材料真伪，映射文件必须由受信任的维护人员提供。

缺少映射、多条映射冲突、无有效审查依据或身份不匹配的证据进入隔离清单。没有证据可追溯的旧聚合原样保留，不复制为有效掌握度。

## 3. 只读试运行与影子库重放

```powershell
python tools/migrate_mastery_scope.py --source-db D:/backups/run/mastery.db --app-db D:/backups/run/app.db --mapping D:/backups/run/reviewed-mapping.json
python tools/migrate_mastery_scope.py --source-db D:/backups/run/mastery.db --app-db D:/backups/run/app.db --mapping D:/backups/run/reviewed-mapping.json --output-db D:/backups/run/mastery-scoped.db --apply
```

没有 `--apply` 时仅输出 JSON 清单，不创建或修改数据库。`--apply` 只创建明确命名的影子库；拒绝覆盖输入或无迁移标识的已有文件。影子库完整保留旧表和公共知识关系。

重放顺序为 `(event_time, 原 evidence id)`。每行只采用本行 `skill_id` 与 `score_ratio`，重算聚合，绝不展开原始 `evidence_json` 中整题的多个标签，或复用可能混合的 `s_before/s_after`。

重算使用当前版本默认 `EngineConfig`；验收时记录该代码版本和配置。旧聚合未保存完整历史引擎配置，不能承诺与旧聚合数值完全相同。

`mastery_migration_rows` 使用 `(backup_id, old_evidence_id)` 作为稳定键，记录导入/隔离及依据。影子库标识同时绑定 Mastery 备份 SHA-256、主库备份 SHA-256 和映射摘要；试运行输出包含两库备份标识。相同来源与映射重复执行不会重复计分；修订映射或更换配套主库备份必须创建新的影子库，以保证时间序列重算完整。中途失败留下的无标识影子库也应保留排查，并使用新路径重建，不能手工删除记录后继续追加。

## 4. 验收、切换和回滚

- 对账：`eligible + quarantined = total`；成功导入数与新 evidence 行数一致；逐学生/知识点核对重算结果。确认旧 evidence 和旧聚合数量未减少。
- 使用两个测试教师、相同学号与相同考试编号验证查询/写入隔离；管理员显式 owner 可访问，无 scope 不可访问。正常 API 不可读取隔离记录。
- 影子库通过 `integrity_check` 后，保持停写，修改 `MASTERY_DB_PATH` 指向影子库；记录切换时刻和文件版本，再启动单个服务/消费进程验证。
- 回滚前再次停写，备份切换后的两库和新增记录；恢复同一维护点的配套版本。不能用旧库直接覆盖并丢弃新证据。回滚旧代码时继续关闭无作用域 Mastery 接口。

CLI 可信映射示例：`{"owner_user_id": 2, "students": [{"student_id": "S001", "student_pk": 42}]}`。它只适用于已核验的本地维护输入；历史恢复必须使用上面的逐证据迁移工具。

## 已执行的临时库恢复演练

2026-09-14，`tests/platform/test_mastery_scope_migration.py::test_backup_shadow_switch_and_restore_preserve_post_switch_evidence` 使用 pytest 临时目录中的合成数据完成以下流程：SQLite backup 配套备份 → 两条旧证据迁入影子库 → 备份切换前影子库 → 切换 store 路径并新增一条 scoped 证据 → 备份切换后库 → 从切换前备份恢复到第三个新文件。

结果：恢复库包含原两条有效证据、两条 legacy 证据和两条迁移登记；切换后备份保留全部三条有效证据，新增记录的 owner/student_pk 为 `(2, 20)`。两个产物均通过 `integrity_check`，切换前备份的 SHA-256 未变化。迁移测试集共 7 项通过，包括更换配套主库备份时拒绝沿用旧影子库。此演练没有切换生产配置，没有访问或覆盖真实数据库。
## 后续事件账本升级

已完成 owner/student_pk 隔离后，事件 ID、历史重放、版本查询及恢复流程见 [Mastery 事件账本升级与恢复](mastery-event-ledger.md)。先在影子库验收再显式启用；事件库不得继续补写 v1 历史。
