# 学习模型离线评估

本工具完成 T13 的导出、基线运行和合成验证；**尚未执行真实数据效果评估**。输出始终包含 `conclusion: not_established` 和 `deployment_enabled: false`，不会更新线上模型或学生学情。BKT（B3）保留为未启用候选。

## 运行

在项目根目录使用 Python。导出器必须显式指定数据库、教师、学生和时间范围，结果仅写 stdout；数据库使用 SQLite `mode=ro`、`query_only` 和一致性读取事务。请只导出已获授权的范围。

```powershell
python tools/export_learning_evaluation.py --db <authorized-copy.db> --owner-user-id 1 --student-id <student-id> --observed-from 2026-01-01T00:00:00Z --observed-to 2026-06-30T23:59:59Z --available-through 2026-07-31T23:59:59Z > evaluation.json
python tools/evaluate_learning_models.py --input evaluation.json --split chronological --train-fraction 0.7
```

`--student-id` 可重复；`student` 切分检验未见学生，`paper` 切分保持整张试卷分组，`chronological` 检验未来作答。默认导出使用随机密钥生成不可直接识别的学生/试卷/作答键；若需要跨次复现，可通过 `--pseudonym-key-file <private-key.txt>` 传入私密固定键。该键不进入输出，且不应与导出文件一起分发。保存一次冻结导出后，评估本身完全可复现。

## 数据与防泄漏契约

- 唯一正文来源是 `approved_report_revisions.evidence_json`；`payload_json` 仅提供当次任务冻结的题目映射。`analysis_jobs.created_by` 与 `reviewed_by` 必须同时匹配指定教师，且学生身份一致。不会读取当前 `analysis_results` 来补写历史。
- `prediction_time` 来自 `observed_at`，`available_at` 来自 `reviewed_at`，输出保留 `time_source`、审核版本与来源哈希。缺失/无时区时间会被排除；旧库无冻结正文的成功任务明确记入 `excluded.legacy_without_frozen_revision`，其中可能包含尚未审核的成功任务。
- 作答身份由教师、学生、项目、题及小题组成。任务重跑与审核修订共用身份；复合题只导出叶子评分点。missing/ungradable、非法数值、待裁决记录不成为负标签。每次冻结审核另存无正文的 `assessment_revisions` 清单，因此后来移除/拒判全部题目也能撤销早先观测。输出不含姓名、学号、答卷正文或图片。
- 特征只使用 `available_at < prediction_time` 的同学生历史，同次考试其他题不进入历史；后到修订可作最终核验标签，但不能提前改变特征。原题知识点映射取首次冻结版本，后续评分修订不覆盖它。
- 时间切分保持整张考试分组，跨越切分时刻的考试被排除；训练标签必须在拟合时刻之前已审核。学生/试卷切分保持整个分组。CLI 先分配作答身份，再通过 `prepare_evaluation_split` 重建历史特征，三种切分均只允许训练组标签作为历史；测试采用 `strict_train_history`，不把较早测试作答结果用于后续测试预测，不属于 prequential 在线更新实验。所有参数、词表与先验仅使用训练分组拟合，测试阶段不调参。
- 样本保留 `history_dependencies` 以追踪实际参与的作答/修订，输出冻结 split manifest。直接调用 `split_samples` 时，若训练或测试特征已引用留出组标签，则拒绝执行并要求重建；不能先在全量数据上计算历史，再仅靠最后分组宣称防泄漏。
- 主目标是下一次独立作答是否满分正确；部分得分不会被当成分数个 Bernoulli 标签。若真实作答时间只能降级到任务创建时间，需按 `time_source` 独立审查，不把该回测当成可靠的真实考试时序结论。

## 基线与指标

| 模型 | 当前实现 |
| --- | --- |
| B0 | 仅在训练集拟合的平滑常数概率；不是复刻旧 EMA |
| B1 | 复用线上 `LearningAccumulator`，按 `skill_weights`（有效时）或多标签等分，在每知识点考试内计算 `sum(a*score)/sum(a*max)` 后跨卷等权；目标题多个知识点等平均，再接仅在训练集拟合、斜率非负的单变量 logistic |
| B2 | 简化正则化 LKT：历史指数、历史对错次数、时间间隔、训练集知识点与参考来源偏置 |
| B3 | BKT 未启用；需独立拟合 guess/slip/learn 并验证可识别性 |

当前固定优化器/正则化配置随结果输出；冷启动回退训练总体先验。导出保留原数值评分与 `binary` 标记；若同知识点同卷混合二元/分值量尺，复用线上 `equal_fraction_mixed_rubrics` 策略，并在样本保留 `scale_policies`。`history_count` 是历史评分点数，`assessment_count` 是历史考试数，两者不混为独立样本。科目/年级分层先验、逐题难度、部分得分回归和真实数据校准尚未启用。B1 不应被当成已校准的页面掌握概率。

二元输出包括 log loss、Brier、AUC、固定分箱校准、参考来源/冷启动分层，以及至少 5 个学生簇时的配对 bootstrap 区间。区间仅描述输入数据上的重采样差异，不能自动触发上线。

评分可靠性单独比较保存的 `automatic_candidate`（兼容 `grading_candidates`）与明确 `manual_review`。保存拒判率、分数比例 MAE、判定一致率和误判正确率；后者以自动判满分的样本为分母。这里学生真实答错但自动/教师都判错，应当算评分一致，不能混用作答预测标签。该工具暂不训练独立评分置信度校准器。

## 验证与限制

```powershell
python tools/run_isolated_platform_tests.py tests/modeling/test_learning_evaluation.py -q
```

测试仅使用临时 SQLite 与合成记录，覆盖教师同学号隔离、源文件哈希不变、冻结正文缺失、后到修订、考试/学生切分、分值权重、训练参数冻结、两个标签的区别、CLI 重复执行和数据哈希校验。没有读取生产数据、调用模型或测量真实准确率提升。

首版适用于小型离线验证集；历史特征构造和 AUC 计算含二次复杂度，不宣称万级数据吞吐。数据扩大前应先测量，再用时间索引/顺序重放及排序 AUC 优化，并保持当前可见性与撤销不变量。

真实效果验收仍需足够的授权审核数据、可相信的作答时间、题目/知识点映射质量和独立教师标签；还需按计划补充训练/验证/测试实验、题型与 OCR 分层、部分分数指标及上线门槛核验。数据不足时保留当前确定性修复，不启用 B2/B3。
