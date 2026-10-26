# ADR-0007：Mastery 数据按所属教师和学生内部 ID 隔离

状态：Accepted（代码与隔离数据验证已完成；生产历史数据尚未迁移）

日期：2026-09-14

关联：[优化实施方案](../plans/system-optimization-2026-09-14.md)、[ADR-0004](0004-mastery-engine-standalone.md)

## 背景

优化前，Mastery 路由只检查 teacher/admin 角色。独立 mastery.db 按裸 student_id 保存掌握度及证据，而主库 students 已有全局 id 和 UNIQUE(created_by, student_id)。既存在跨教师查询和写入，也存在不同教师相同学号的数据混合风险。

主库 student_state_snapshots 来自 approved review，和独立 Mastery 是两条链路；本次实现保持该边界。实施证据与限制见[验证记录](../testing/system-optimization-baseline.md)。

## 决策

1. 复用 students.id 作为 student_pk、students.created_by 作为 owner_user_id，不新增租户体系。
2. student_mastery 增加这两个非空字段，以 (owner_user_id, student_pk, skill_id) 为主键。evidence_chain 增加同样字段，并为 (owner_user_id, student_pk, event_time) 和 (owner_user_id, source_type, source_id) 建索引。旧 student_id 仅作为展示或历史标识，不再作为隔离边界。knowledge_graph 保持公共知识关系。
3. Flask 获取已认证操作者，应用服务解析可信 owner/student_pk 后调用引擎。教师作用域固定为本人；管理员请求必须明确目标 owner。客户端提交内部 ID 不等于取得权限。
4. exam 查询同时限定 owner、source_type='exam' 和 source_id。关联 Paper Project 的请求还需校验项目归属，不能把外部考试编号一概当作 project_id。
5. ingest 先验证整个批次的身份和输入，再在 mastery.db 内一次事务更新掌握度及证据，任一记录非法则零写入。应用审计保留 actor 与 owner 的区别。
6. mastery_api.py 的查询服务、独立 HTTP/CLI 入口一起适配。平台作用域数据通过 Flask 授权访问；保留的独立工具只允许本地受信任映射，不得以未认证的 owner 参数开放平台数据库。
7. 主库 mastery_events 新记录在 payload 内逐条保存解析后的 owner/student_pk，created_by 仍表示操作者。本轮保证 mastery.db 内掌握度和证据的事务一致性，不宣称跨两个数据库原子提交，也不增加新的 ingest 幂等接口。跨库审计可靠补写与超时重复提交仍是后续独立优化项；日志不能证明进程崩溃后可自动恢复。若进一步实施，需要另行明确请求幂等键、载荷冲突语义及持久化待补写记录。

## 历史数据迁移

- 在影子库执行迁移。先生成只读清单，逐条核验可追溯的事件、项目/审查记录、学生身份和时间一致性。
- 当前某学号只有一位学生，或旧 mastery_events.created_by 有值，都不足以证明历史归属；旧接口允许越权，created_by 只是调用人。
- 有可靠来源且归属唯一的证据，按 (event_time, original_id) 重放并重新计算聚合；不直接复制可能已混合的 student_mastery 或 s_before/s_after。现有 evidence_chain 是每题每知识点一行，重放每行只使用该行 skill_id 和 score_ratio，不能再次展开 evidence_json 中整题的多个 skill_tags。
- 缺失、冲突、歧义记录保留在隔离档案和迁移清单，正常 API 不可读取。人工映射必须包含依据和审计，不静默复制给多名教师。
- source_type/source_id 不能单独作为证据去重键：同一考试有多题。迁移以“源库备份标识＋原 evidence id”建立稳定映射，迁移版本只作元数据，重复运行或升级脚本不得重复计入。
- 上线前暂停两个数据库的全部写入者，形成配套 SQLite backup、版本和校验清单；完成 integrity_check、数量对账及跨账号验证后切换。
- 回滚先保留切换后的新增数据，再恢复配套版本；不能用旧库覆盖并丢掉新增记录。回滚期间旧版无作用域 Mastery 接口继续关闭。

## 备选方案与取舍

| 方案 | 取舍 |
| --- | --- |
| 只在路由检查学生是否存在 | 不能阻止同学号混写，也不能保护应用/独立工具入口，不采用 |
| 每位教师一份 mastery.db | 增加连接、迁移和备份管理成本，不采用 |
| 新建组织/租户系统 | 当前已有教师归属模型，本轮不需要 |
| 复用现有身份并显式存储作用域 | 需要迁移两张业务表，但边界清楚、可验证，采用 |

## 验收

- 两名教师使用相同 student_id/source_id，查询、写入和考试汇总互不影响；伪造 owner/student_pk 被拒绝。
- 非法批次零掌握度/证据写入，所有入口都使用可信 owner/student_pk。
- 唯一、歧义、缺失三类历史样本分别得到可核验结果；一题两知识点迁移后仍为两次更新，重复迁移不加样本；主库 approved review 和学生快照契约不变。

## 后果

权限从 HTTP 贯穿到数据键，避免应用层检查与存储语义分离。历史数据清理需要来源审查，无法保证每条旧证据都能自动归属。该成本必须在上线前显式核算，不能用默认教师填充来绕过。
