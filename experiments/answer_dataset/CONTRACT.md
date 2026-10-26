# 真实答卷样本准备 v1：规格与实施计划

用户已授权执行上一轮建议的下一步：制作真实样本清单与人工标注模板。此次交付是数据准备工具及实际运行产物；不将历史AI输出充当人工真值，不运行外部模型，不更改生产流程或上一轮冻结实验。

## 目标、边界和验收

1. 扫描指定本地图片目录，读取图像头信息与文件SHA256，生成去重候选清单；可读清单仅用内容ID，原文件定位单独保存在local_only的private_index.json中。跳过链接、无效图片及非图片，不解ZIP/PDF，不读生产数据库。可重复运行得到相同ID和排序；输出必须新建。
2. 按固定seed预选最多20个图像资产作为标注流程先导材料，不宣称代表20份答卷或分层测试集。生成相互独立的A/B空白JSON及人工裁决空白JSON，另生成CSV定位工作单。所有真值、学生/模板归属、脱敏确认、质检状态初始为空或pending。
3. 校验原文、题号/子题、原图框、完整字符区间及状态；只有填完独立标注并人工裁决、确认脱敏、明确分组及划分的材料才可冻结。验证不能代替人工判断字迹、框完整性或标注独立性。
4. 学生、试卷模板及相同图片内容形成连通分组；不允许跨dev/test泄漏。单一连通组或缺失归属时停止划分，不能退回逐图随机切分。裁剪图只能支持crop范围验证，不能冒充全页/跨页实验。

## 文件与职责

- 父agent：本规格、命令行`prepare.py`、标注流程说明、合成操作样例、集成与实际执行。
- 清单agent：只写`inventory.py`、`splits.py`及对应测试。
- 标注agent：只写`annotations.py`及对应测试。
- 复核agent：只读独立检查协议、工具和实际结果。
- 测试目录`tests/answer_dataset/`，实际结果`outputs/answer_dataset_preparation/`，UTF-8无BOM。既有生产改动不触碰。

## 统一数据合同

`schema_version`固定为`answer_dataset_v1`。所有真值样例必须标记`synthetic: true`并与真实候选输出隔离。

### 候选清单与来源

`scan_sources(sources: list[dict]) -> tuple[dict, dict]`；source包含`source_id`、`root`（Path）、`source_kind`（`answer_crop`或`unclassified_image`）。

manifest形状：`{schema_version, assets: [...], summary: {...}}`。每个asset含`asset_id: "asset_"+完整sha256`、`sha256`、`width`、`height`、`byte_size`、`media_type`、`source_kinds: list[str]`、`source_ids: list[str]`；内容相同的图片只有一项，可来自多个来源。manifest不含原文件名或路径。private_index形状：`{schema_version, local_only: true, roots: {source_id: absolute_root}, assets: {asset_id: [{source_id, relative_path}]}}`。

summary至少含`image_files_seen`、`unique_assets`、`duplicate_files`、`invalid_images`、`skipped_links`、`non_image_files`。ID和输出顺序确定；不得把有损压缩/裁剪不同的图片称作已去重的同一答卷。Pillow仅用于元数据和格式验证，不OCR/识别；不支持的多帧图片单列为无效。

### 标注JSON

```json
{
  "schema_version": "answer_dataset_v1",
  "synthetic": false,
  "phase": "independent_a",
  "annotator_id": null,
  "source_annotations": null,
  "samples": [{
    "sample_id": null,
    "student_group": null,
    "template_group": null,
    "split": "unassigned",
    "evaluation_scope": "crop",
    "asset_ids": ["asset_<sha256>"],
    "privacy_status": "pending_review",
    "source_role_confirmed": false,
    "grouping_confirmed": false,
    "review_status": "pending",
    "question_scope": [],
    "answers": [],
    "notes": ""
  }]
}
```

`phase`为`independent_a|independent_b|adjudicated`。question_scope项为`{question_id: str, sub_question_id: str|null}`；每个目标只出现一次。answer形状：

```json
{"question_id":"Q1","sub_question_id":null,"status":"answered","student_answer_text":"-4，单位cm。","regions":[{"asset_id":"asset_<sha256>","bbox":[0,0,100,30],"text":"-4，单位cm。","start":0,"end":8}],"notes":""}
```

字符计数使用Python Unicode字符计数，不按UTF-8字节或JavaScript UTF-16计数。

status为`answered|blank|unseen|unclear`；answered要求非空原文和区域，blank要求空原文且至少一个空文本的空白答题区框，unseen要求空原文及空regions（未见相应页面/区域），unclear要求可见区域、保留可辨部分并以`[无法辨认]`标注未知。不得将blank与unseen混为自动零分。

region bbox为未进行EXIF自动旋转的存储像素坐标`[x0,y0,x1,y1]`，整数且0<=x0<x1<=width、0<=y0<y1<=height；asset_id必须属于当前sample。各region按原答阅读顺序排列；`text == student_answer_text[start:end]`，区间必须从0开始连续无重叠覆盖全部原答，包括标点和单位。仅有图片框并不能由程序确认覆盖完整，仍须人工目视复核。

`source_annotations`裁决后为`{a_sha256: str, b_sha256: str, annotator_a: str, annotator_b: str, decision: "agreed"|"resolved"}`；两人和裁决者三者ID不同。独立标注不要求已裁决，`review_status`可为pending；裁决完成为adjudicated。privacy_status确认为approved，source_role_confirmed与grouping_confirmed为true；student_group/template_group/sample_id填本地伪名，不填学生姓名/学号。source_role_confirmed表示人工目视确认是相应范围的学生答卷，grouping_confirmed表示人工核对同一学生、模板及同源裁剪/重编码图的归属；来源不明不得为每图新建伪名绕过隔离。

### 校验、分组和冻结API

`validate_annotations(document, manifest, *, require_ready=False) -> {valid: bool, errors: [{path,code}], warnings: [{path,code}], summary: dict}`。draft允许null元数据和空question_scope/answers并警告，已提供的非法值仍拒绝。require_ready要求非空样本/题目、完整目标答案与分组、dev/test划分、隐私approved、phase=adjudicated、review_status=adjudicated及两份源标注的SHA256和不同人员ID。validator验证结构并保留synthetic标志；freeze默认拒绝synthetic=true，仅显式--allow-synthetic-demo可生成标明synthetic_demo的演示产物，不得当真实验证集。

`assign_splits(samples, manifest, *, seed=1729, test_fraction=0.3) -> list[dict]`。保留原顺序返回深拷贝；校验非空唯一sample_id、student_group/template_group和存在的asset_ids。按共享学生、模板、图片SHA256构建连通分量；至少2个分量，用固定seed的分量哈希排序分配，test分量数round(比例*分量数)并限制1..N-1；实际样本比例可能不同，应报告。元数据不充分/无法隔离则ValueError；禁止修改输入。

`split_leaks(samples, manifest) -> list[dict]`：检查每个student_group/template_group/sha256是否同时出现在dev和test，返回`{kind, value, splits}`，确定排序；缺失分组由校验器处理，不当作独立组。

父agent冻结CLI还必须验证：A/B文件有效且phase对应、synthetic一致、人员ID不同，并分别完成全部目标的原文/状态/区域（不能仅以draft有效判断完成）；原图/目标域与裁决文档一致；源文件哈希匹配；decision=agreed时裁决原文/框/状态必须与A/B一致，resolved允许人工改动但须在差异样本notes写裁决依据。通过private_index在冻结时复查使用图片的字节哈希和尺寸、限制定位路径在声明root内；原图变化则拒绝。任何未就绪条件均以非零退出并保存问题；不生成可用gold。

## 实施顺序与验证

1. 冻结合同比例/坐标/状态语义；清单与标注校验并行先写行为测试、确认失败后最小实现。
2. 父agent制作模板、CSV工作单、A/B差异与冻结CLI；用合成图片及独立手写样例JSON走通校验→对照→分组→冻结，不把模拟人员声明称作真实人工标注。
3. 对实际目录生成清单与20资产空白工作包，执行draft校验并证明ready校验/冻结会拒绝空真值；读取图像元数据但不展示/外传真实作答。
4. 运行focused tests、UTF-8/路径/Markdown链接/git diff检查；独立复核计数、泄漏防护、未读取AI结果当gold及上一轮冻结哈希未变。

命令接口：`python -m experiments.answer_dataset.prepare inventory|validate|compare|split|freeze|demo --help`，具体参数在README中交付。无需更改Flask/React/依赖/配置，不运行前端构建或全量生产测试；必要测试为本目录行为及CLI集成。
