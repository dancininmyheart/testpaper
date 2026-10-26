# Mastery 事件账本升级与恢复

适用实现：`mastery_ema_v2`，独立 Mastery 数据库。主库的审核证据和学生状态快照有独立迁移流程，本工具不会把两库联写伪装成一个事务。

## 切换前提

- `MASTERY_EVENT_LEDGER_ENABLED` 默认 `false`，仅提供已隔离的 v1 兼容窗口。历史迁移验收之后才显式启用；本次开发没有切换真实数据库。
- 生产者必须在一次真实作答首次发送之前保存稳定的 `event_id`。重试复用 ID、revision 和正文；同题再次作答使用新 ID。不能在网络重试时随机生成 ID，也不能按题号、考试或时间去重。
- 修订使用同一 ID、递增 `revision` 和 `expected_revision=revision-1`；作废用 `state=void`。同 ID/revision 不同内容返回 409，整批回滚。恢复作废事件需要新的完整 active 修订。
- HTTP 仍按 owner 和内部 student_pk 授权，管理员跨 owner 必须显式指定。无 scope 的旧独立 HTTP 不恢复；CLI 需要可信学生映射及明确 actor。请求不得提供保留字段 `_origin`。

## 只读预检和影子导入

1. 暂停所有相关写入者，分别通过 SQLite backup API 完成 Mastery 和主库备份，关闭备份连接。不要复制尚有活动 WAL 的单个数据库文件。记录两个备份的 SHA256、代码版本、操作员和停写窗口；两库一致性来自这个维护窗口，不是跨库事务。
2. 如果历史仍只有裸学号，先按 [作用域迁移](mastery-scope-migration.md) 完成人工证据映射；无法唯一证明身份的旧记录继续隔离。事件迁移不会重新猜归属。
3. 对备份执行默认只读预检。以下路径是示例，运行前替换为已验收备份；`actor-user-id` 必须是配对主库备份中的管理员。

```powershell
python tools/migrate_mastery_events.py --source-db D:/backups/mastery-scoped.db --app-db D:/backups/app.db --actor-user-id 1
python tools/migrate_mastery_events.py --source-db D:/backups/mastery-scoped.db --app-db D:/backups/app.db --actor-user-id 1 --output-db D:/backups/mastery-events-shadow.db --apply
```

4. 检查清单的 eligible/quarantined 和逐行原因。每个旧 `evidence_chain.id` 产生一个稳定的 `legacy:<backup_hash>:evidence_chain:<id>` 事件，只保留该行 skill_id。即使同题、同考试、同时间，也不合并；原 skill_tags 不再次展开。遗留行计入 `legacy_skill_row_count`，不能声称它们是可识别的真实 attempt。
5. 影子库保留原 `evidence_chain`、`student_mastery`、legacy 表及 `mastery_migration_rows` 的完整原行和 ID。新事件通过 origin_backup_id/source_table/origin_row_id 定位到本次备份原行。较早 scope 迁移表没有明确的新 scoped 行 ID 对应键，因而 `prior_scope_lineage=unresolved`；原账表保留供核查，不能凭内容猜出更早对应关系。
6. `mastery_event_migration_source` 绑定 Mastery 备份 hash、配对主库备份 hash、模型版本和完整配置 hash；任何不符都要求新影子文件。重复应用同一份输入只返回 duplicates，不新增修订。各 owner 独立提交；中途失败可重跑，逐行对账表在事件提交后补齐，不宣称所有 owner 在一个事务中完成。克隆后尚未建立 marker 就中断的文件不可覆盖重用，应使用新的输出文件。
7. 核对 integrity_check、导入行/隔离行数量、稳定 ID、旧表保留及抽样固定 as_of/data_version/config_hash 查询。源库和配对主库的 hash 必须保持不变。通过后在停写期间将配置指向影子库，显式启用开关，再恢复支持事件 ID 的生产者。

## 查询、版本与审计边界

- 一批新修订共享同一个 commit_version，即该实际事务的最大 seq。`data_version` 只能选择 owner 已提交的边界或 0；不能选择半批中的 seq。返回的各条 receipt 保留原提交版本。重复请求不生成新的版本。
- 回放先按 data_version 选每个事件的最新修订，再按 occurred_at 限制 as_of；排序固定为 occurred_at、event_id。到达 seq 不决定同一时刻的 EMA 顺序。修改时间或删除技能会重算受影响学生的整个 v2 投影。
- 所有视图返回 model_version/config_hash/data_version/as_of；`recorded_mastery` 是最后观测更新值，`as_of_estimate` 才包含截至查询时刻的遗忘。兼容的 mastery/last_update 保留记录语义。无观测返回空技能/unestimated；uncertainty 为 null/not_calibrated，不把最后一次模型 confidence 当掌握度置信区间。
- 配置完整 JSON 注册在只增不改的表中。A 阶段保留 eta=0.25、lambda=0.008/天、初值=0.5 和既有来源权重；这次修正确性并未证明预测准确率提高。
- 主库 mastery_events 只是镜像审计。账本提交后镜像失败仍明确返回 `mastery_committed_mirror_failed`；重复提交返回 `duplicate_not_mirrored`，不会重复应用，也不承诺自动补审计。维护者应保留 receipt，在独立维护流程核对差异。
- 已有事件账本数据的 owner 禁止恢复 v1 写入，旧 scope 迁移工具也拒绝向事件库补写 v1 历史。降低开关不能成为继续写入旧投影的回退手段。

## 恢复演练与回退

回退前再次停写，并用 SQLite backup 保存切换后的完整事件库。将此前已验收影子备份恢复到**第三个新文件**进行核对，禁止直接覆盖当前库或删除用户文件。恢复早期视图用于排查时，切换后事件必须继续保留在后备份；实际恢复服务应从最新账本重放兼容算法，不能把新作答和修订丢回旧快照。无法安全重放时，暂停相关模型更新并提供有时间标记的只读结果。

`tests/platform/test_mastery_event_migration.py::test_shadow_correction_keeps_legacy_origin_and_restore_preserves_new_events` 已在临时数据库完成演练：初始 3 条旧技能行导入为 3 个事件；SQLite backup 保存切前影子；追加 1 个历史修订和 1 次真实新作答；切后备份含 5 条修订；早期备份恢复到第三文件后仍有原 3 条事件。三份库 integrity_check 均为 ok，旧 evidence_chain 均保留 3 行，新增两条仍保留在切后备份，修订的历史 origin 未丢失。未接触真实学生数据。

## 本地性能证据

2026-09-14，Windows、CPython 3.13.5、SQLite 3.45.3；每档 20 个独立临时数据库、单 owner/学生/技能，每次导入全新稳定 ID 的同时间合成事件。建库不计时，事务计时包含 BEGIN、追加、完整学生重放、投影与 COMMIT；请求规范化在事务外。下表单位为毫秒，P95 采用 nearest-rank 的第 19/20 个样本。

| 事件数 | 事务 P50 | 样本 P95 | 最大值 | 完整调用 P50 |
| --- | ---: | ---: | ---: | ---: |
| 100 | 4.71 | 6.40 | 7.19 | 7.88 |
| 1,000 | 40.83 | 47.07 | 48.49 | 70.21 |
| 10,000 | 566.32 | 946.87 | 1068.29 | 932.79 |

这组小样本满足计划中的 1,000 条 250ms、10,000 条 1s 的事务 P95 预算；10k 最大样本仍超过 1s。之前 5 次测量取 max 只算保守近似，不能称为可靠统计 P95。结果仅说明此本地合成场景，不能作为多技能、长期历史、并发写入或生产存储的延迟保证；实际规模超出预算时再引入带版本 CAS 的事务外重算，仍须完整原子发布。

## 验证

```powershell
python tools/run_isolated_platform_tests.py tests/platform/test_mastery_event_ledger.py tests/platform/test_mastery_event_replay.py tests/platform/test_mastery_as_of.py tests/platform/test_mastery_event_producers.py tests/platform/test_mastery_event_migration.py tests/platform/test_mastery_access_control.py tests/platform/test_mastery_scope.py tests/platform/test_mastery_scope_migration.py -q
```

测试覆盖内容冲突、真重做、批内和跨连接 CAS、晚到/相同时刻、修订/作废/技能删除、历史边界与读时衰减、主库镜像失败、scope 授权、迁移幂等、配置绑定及恢复演练。仅合成数据验证算法不变量，不代替授权真实数据的效果评测。
