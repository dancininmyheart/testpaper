# 真实答卷样本准备工具

本地扫描、去重、人工标注模板、独立标注差异、分组与冻结。只新增研究工具，不接入生产评分/学情，也不请求模型。

- [规格与实施计划](CONTRACT.md)
- [人工标注指南](ANNOTATION_GUIDE.md)

从项目根目录执行，所有输出选择新目录：

```powershell
python -m experiments.answer_dataset.prepare inventory --output outputs/answer_dataset_preparation/real_new
python -m experiments.answer_dataset.prepare demo --output outputs/answer_dataset_preparation/demo_new
python -m pytest tests/answer_dataset -q -p no:cacheprovider --basetemp outputs/answer_dataset_preparation/pytest_new
```

inventory默认只扫描`outputs/answer_sheet_crops`和`outputs/platform/storage`中的受支持图片后缀，其他文件只计数，不读取内容。Pillow读取图像头和执行格式验证，不做OCR或识别。PNG等格式验证可能读取压缩数据；这不表示已经检查全部可见内容。

工作包包含：

| 文件 | 用途 |
|---|---|
| manifest.json | 去重内容ID、SHA256、图像尺寸、来源类型；不含原路径 |
| private_index.json | 本地原图定位，含原路径，不分享、不提交Git |
| selected_assets.json、worklist.csv | 可复现的20资产预选及协调工作单 |
| annotation_a.json、annotation_b.json | 两人分别填写，初始原文及答案均为空 |
| adjudicated.json | 第三人裁决模板，初始未完成 |
| draft_validation.json、ready_validation.json | 允许编辑的草稿与不可冻结的未就绪状态 |
| preparation_report.json、START_HERE.md | 计数、状态、源码/清单哈希及起步说明 |

手工填完后验证独立稿、比较差异（此处路径以real_new为例）：

```powershell
python -m experiments.answer_dataset.prepare validate --annotations outputs/answer_dataset_preparation/real_new/annotation_a.json --manifest outputs/answer_dataset_preparation/real_new/manifest.json --report outputs/answer_dataset_preparation/real_new/check_a.json
python -m experiments.answer_dataset.prepare validate --annotations outputs/answer_dataset_preparation/real_new/annotation_b.json --manifest outputs/answer_dataset_preparation/real_new/manifest.json --report outputs/answer_dataset_preparation/real_new/check_b.json
python -m experiments.answer_dataset.prepare compare --a outputs/answer_dataset_preparation/real_new/annotation_a.json --b outputs/answer_dataset_preparation/real_new/annotation_b.json --manifest outputs/answer_dataset_preparation/real_new/manifest.json --report outputs/answer_dataset_preparation/real_new/comparison.json
```

比较报告中的source_annotations提供A/B实际文件哈希和人员ID；复制到裁决稿后再人工填decision、裁决依据及确认字段。compare不会自动产生gold。

裁决、分组与冻结：

```powershell
python -m experiments.answer_dataset.prepare split --annotations outputs/answer_dataset_preparation/real_new/adjudicated.json --manifest outputs/answer_dataset_preparation/real_new/manifest.json --output outputs/answer_dataset_preparation/real_new/split_v1
python -m experiments.answer_dataset.prepare validate --annotations outputs/answer_dataset_preparation/real_new/split_v1/annotations_split.json --manifest outputs/answer_dataset_preparation/real_new/manifest.json --ready --report outputs/answer_dataset_preparation/real_new/ready_check.json
python -m experiments.answer_dataset.prepare freeze --a outputs/answer_dataset_preparation/real_new/annotation_a.json --b outputs/answer_dataset_preparation/real_new/annotation_b.json --adjudicated outputs/answer_dataset_preparation/real_new/split_v1/annotations_split.json --manifest outputs/answer_dataset_preparation/real_new/manifest.json --private-index outputs/answer_dataset_preparation/real_new/private_index.json --output outputs/answer_dataset_preparation/real_new/frozen_v1
```

格式/就绪不通过退出码2；freeze仅保存freeze_report.json，不保存gold.json。synthetic样例默认不能作为真实集冻结；只有显式`--allow-synthetic-demo`才可生成标为synthetic_demo的演示gold。

演示会实际检查：独立稿差异、显式合成数据隔离、完整字符区间遗漏拒绝、源图变化拒绝及无泄漏划分。演示的模拟人员ID和程序填入答案不代表真实人工标注。

本工具将manifest、私有定位和gold分开保存，但尚未提供端到端模型评测器；未来调用模型必须只传公开图像与题目，不把人工gold或裁决信息拼入提示。所有本地产物留在已忽略的outputs目录中。
