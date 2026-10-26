# 答卷原文证据绑定受控实验

本目录只实现独立研究原型，不接入生产评分或学生学情。方案见[PROTOCOL.md](PROTOCOL.md)。输入是人工构造的转录文本，不是手写图像。

从项目根目录执行：

```powershell
python -m pytest tests/experiments -q -p no:cacheprovider --basetemp outputs/answer_evidence_experiment/pytest_tmp_new
python -m experiments.answer_evidence.run --mode offline --output outputs/answer_evidence_experiment/offline_new
python -m experiments.answer_evidence.run --mode live --split dev --limit 1 --max-calls 2 --output outputs/answer_evidence_experiment/preflight_new
python -m experiments.answer_evidence.run --mode live --split test --max-calls 48 --output outputs/answer_evidence_experiment/live_new
python -m experiments.answer_evidence.run --mode replay --input outputs/answer_evidence_experiment/live_new --output outputs/answer_evidence_experiment/replay_new
```

`live`使用已有环境配置，执行外部模型请求；其余模式不请求模型。运行目录必须新建，避免覆盖既有结果。pytest的basetemp也应选择新的实验临时目录。`replay`重算已保存响应，输出中的调用数是原运行的历史用量，并非重放新增请求。

2026-10-19本次执行：

- `preflight_v1`：dev 1场景、2次调用；成功。
- `live_v1`：test 24场景、48次调用；正式结果。共50次实际model invoke，没有兼容回退或额外重试。
- `offline_v1`：初次实现检查，发现跨片段清洁候选引用含题号标签，已保留供审计，不作为最终结果。
- `offline_v2`：仅修正离线清洁候选连续摘录生成；没有改数据、模型提示、校验规则或主要终点。
- `offline_v3`：正式E1结果；与正式E2使用相同运行源码。另修无效引用类型和不可达主要比较区间的处理，失败熔断改为锁存；正式48次采样之前完成。
- `offline_replay_v3`、`replay_v1`：分别重放E1、E2；指标与逐目标判断逐字节一致。

源码哈希、公开数据哈希、调用计量见各运行的`manifest.json`、`calls.jsonl`和`metrics.json`。主指标按冻结协议比较文本，不把引用缺陷直接当作答案错误。报告另外计算故障实际修改目标的检出情况，避免未修改的伴随目标稀释检出率；同文错绑须看来源归属辅助指标。

生成本次中文报告及图表（不请求模型）：

```powershell
python -m experiments.answer_evidence.report
```

本次模型实验没有观察到后处理校验的增益。引用相等不保证摘录完整、题号归属正确或上游转录正确。后续真实图像试验需单独冻结经人工校对的图像、文本和归属真值。
