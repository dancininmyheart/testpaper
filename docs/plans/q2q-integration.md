# Q2Q 单题改编集成方案

2026-12-13 · 评审稿 · 本地基线 `779e4c6` · [Q2Q 基线 077641a](https://github.com/ch-666-six/Q2Q_20261213/tree/077641a23a8a170ddf997598be09cd6cf605fd5a) · [架构决策 ADR-0010](../adr/0010-q2q-question-variants.md)

## 实施记录

当前改编规则来自 [Q2Q 42c77cc](https://github.com/ch-666-six/Q2Q_20261213/tree/42c77ccd28976e35aec0abdbf46993f8104945df)。系统先规划如何重构题面并引入新增考点，再按方案生成并独立验题。课程知识点已覆盖主要数学任务时，设参数、换元或整体代入等解法记录在解题思路或数学关系中，不因解法缺少独立条目而转人工复核。

两种入口已接入。操作和配置见[使用指南](../platform_user_guide.md)。下文保留设计时的评审记录。实际接口见[蓝图](../../backend/api/routers/question_variants.py)，任务表由迁移 0007 创建。结果路径按任务 ID 和执行轮次计算，不另存 result_ref。请求摘要用 input_hash，输入快照用 payload_json。详情按权限返回原图地址和修订权限。

已用隔离数据库和模拟外部响应验证项目题、上传、改题、权限和导出。实际模型质量、服务费用、排队时延需在真实使用中评估。

## 1. 教师要完成什么

教师从一道初中数学题生成一道新题，查看分步解答和验题依据，判断能否用于课堂。新题保留原题全部主考点、必要次考点及其角色，恰好新增方案指定的一个必要次考点。保持主要解法和求解目标类型，最多增加一步推理，不增加独立作答任务。验题通过后由教师主动导出。

| 入口 | 教师操作 | 系统行为 |
| --- | --- | --- |
| 项目工作台 → 查看试题 → 以题生题 | 选择一题，确认预览中的题干、选项和小问 | 使用已确认的数据库版本，跳过 OCR。即使原题没有参考答案也可改编 |
| 导航 → 以题生题 → 上传单题 | 上传一张 PNG/JPG/JPEG，允许同题多问 | 无须建项目。提取公式、选项、小问与图形引用。多题提示裁剪，缺关键条件转复核 |
| 以题生题 → 最近记录 | 重新打开任务，查看原题与新题、处理阶段和验题依据 | 显示项目来源或图片来源，按权限列出历史。刷新页面不会再次生成 |

共用详情页 `/question-variants/:jobId`。桌面左右对照，窄屏上下排列。默认先看题面，展开可看解题步骤、最终答案、主次考点差异、独立解答、符号校验覆盖及每轮问题。遇到待复核，优先显示原因与具体动作，如“图片有两道题，请裁剪后重新上传”。无候选时不展示空答案卡。

首版保留上游 JSON 数据和通过后的 Markdown 阅读版。页面使用“验题通过”，同时显示哪些检查由模型完成。通过不代表数学证明。暂不自动发给学生，不自动替换原题，不接入整卷逐题重算、错题推荐、题库和 PDF 组卷。

## 2. 两个入口如何汇合

```mermaid
flowchart TD
    P[项目与题号] --> S[读取已确认原题并冻结快照]
    I[单题图片] --> O[MinerU 与题面解析]
    S --> Q{原题完整且只有一道题}
    O --> Q
    Q -->|否| R[待复核]
    Q -->|是| K[筛主题并匹配主次考点]
    K -->|依据不足| R
    K --> L[筛选关联考点并规划最多三个方案]
    L -->|无可行方案| R
    L -->|首选方案| G[按方案重构条件或运算结构并生成解答]
    G --> B[仅给新题题面独立求解]
    B --> V{匹配考点并核对题面差异、方案与答案}
    V -->|证据不足| R
    V -->|明确失败且未满三轮| T{如何修订}
    T -->|原方案局部修正或重写| G
    T -->|切换方案且有备选| N[选下一方案并清空上轮修订稿]
    N --> G
    T -->|审核要求换方案但无备选| R
    V -->|三轮失败| F[保留末轮候选及问题]
    V -->|通过| D[允许教师导出]
```

### 项目题的转换规则

- [PaperService.approve_questions](../../backend/application/paper_service.py) 将编辑后的内容存入数据库，随后进入 `review_answers` 或 `ready`。[现有一致性测试](../../tests/platform/test_review_question_consistency.py) 要求教师修改优先。首版建议在 `review_answers`、`ready`、`completed`、`paper_ready` 开放新提交，其他状态仍能看已有记录。服务端检查项目与题号的归属，未确认草稿不能提交。
- 从 `PaperRepository.get_questions(project_id)` 读取，复用审查页的正文优先级。取 `content`、`raw.options`、`raw.sub_questions` 和父子关系，按原顺序生成 [Question](https://github.com/ch-666-six/Q2Q_20261213/blob/077641a23a8a170ddf997598be09cd6cf605fd5a/q2q/models.py) 的 `stem/options/subquestions`。禁用旧 OCR 产物覆盖、页面草稿直传和把小问拼平的[整卷适配器](../../backend/application/exam_generation_service.py)。
- 本地 [MinerU 提示词](../../backend/application/mineru_extraction.py) 允许选项已在正文。仅在可确定对应时去重。独立子题若依赖母题，补全公共条件并以整道题为单位预览。无法无损拆分、缺图形条件或题型不明时转复核。明确的 `fill/solve` 映射为填空题/解答题，`choice` 本身无法区分单选与多选，需教师确认。只改本次输入副本。
- 仅有一个带编号的小问且条件完整时，保留原编号。图片解析不因缺大题号或不确定是否还有其他小问而单独触发复核。前端和 Markdown 按题干、选项、小问依次输出。
- 例如第 12 题含两个小问，教师已将原式的减号修正为加号。预览和分析必须使用加号，保留两个独立小问。候选只剩一个小问即验题失败。原题答案、学生作答、姓名和评分均无需发送给模型。

### 上游能力与本地分工

| 能力 | 集成方式与约束 |
| --- | --- |
| 输入与解析 | 将上游 `Pipeline.run(image)` 拆为图片准备和共用的结构化处理入口。复用本地 MinerU 客户端获取 Markdown 与受控图片引用，接 Q2Q Parser。项目题省略这两步。保留题数、缺图、未知题型、解析问题等同一组检查 |
| 知识点 | [课程库](../../Test_to_Test_Paper_Generation/exam_generator/knowledge.json) 按 `topic_id` 和考点原文核实引用，按主题内从 1 开始的顺序分配 `point_id`，如 `A1-2-3`。重复、无法核对或缺主考点时转复核。跨任务比较编号前先比对 `knowledge_sha256` |
| 候选范围 | [候选筛选](../../backend/infrastructure/ai/q2q/knowledge.py) 限与所服务主考点同领域、同分支的条目，排除原题已有考点和无法解析年级的候选。整学年、斜杠分隔的多个年级及“七年级~九年级”按所含学期展开。取各主考点和必要次考点最早适用学期中的最晚值作为上限，候选的最晚适用学期不得超过该上限 |
| 方案规划 | 模型按临时 `candidate_id` 选择配对。[排序](../../backend/infrastructure/ai/q2q/planning.py) 优先考虑“条件组合”和“运算结构”，其次是“间接提取”，再依次比较新增步骤、阅读量是否增加、是否同主题和候选顺序。按去除空白的 `reconstruction` 去重，优先各取一个不同的 `change_type`，再按排序补足，最多三个方案 |
| 题面差异 | [判重](../../backend/infrastructure/ai/q2q/novelty.py) 比较规范化后的题型、题干、选项和小问，并检查常见单问 LaTeX 方程组与求值式是否同时照搬。模型另行核查新增步骤完成后能否还原原题。通过要求 `audit.novelty_sufficient` 为真且 `audit.source_recoverable_after_added_step` 为假 |
| 生成与验题 | 盲解仅看新题。[验题器](../../backend/infrastructure/ai/q2q/agents/verifier.py) 独立匹配新题考点并核对方案。模型检查学生获取关键关系的方式是否改变，纯化简题检查运算结构，并核实新增点是否不可绕过。继续核对题型、选项、小问数、条件、难度、答案等价性和[整式校验](../../backend/infrastructure/ai/q2q/math_checks.py) |
| 校验覆盖 | 对主考点 A1-2 中的“整式的加减（合并同类项、去括号）”，缺少可核验等式或答案不得通过。其余题显示 `verified/error/not_applicable` 的真实含义。保留表达式白名单与复杂度限制 |
| 模型与配置 | 在 `backend/infrastructure/ai/` 适配现有 profile 和 mock，保留 JSON Schema、截断检测和有限纠错。配置采用服务端白名单。只由一层负责网络重试。不照搬 CLI、凭证、输出目录或整份 YAML |
| 依赖与来源 | 上游根目录未见 LICENSE。引入代码和提示词前确认复用授权并记录提交号。核对 [backend/requirements.txt](../../backend/requirements.txt) 与上游依赖，重点是 SymPy、Pydantic 2.10+。只有直接使用相应 SDK 或 YAML 时才引入对应依赖。验证 Docker 镜像能加载课程库与提示词 |

**成本估算。** 原题分析 2 次、方案规划 1 次，每轮生成 1 次、盲解 1 次、新题分析 2 次、综合审查 1 次。无图项目题首轮通过约 8 次模型请求，三轮均完整执行约 18 次。同一次执行中，规范化后相同的候选题面可复用无疑点的考点分析，每次命中省去 2 次请求。上传图片另加 MinerU 和一次题面解析。以上未计网络重试、截断重试、格式纠错和图形核对。实际费用及耗时待测。

## 3. 任务、接口与数据

### 执行与验题分开记录

新增 `question_variant_jobs` 一张表，初期不拆尝试明细表。保留 `job_id, created_by, source_kind, project_id?, question_id?, parent_job_id?, request_id, input_hash, input_json, config_json, status, stage, execution_no, outcome, candidate_attempt, issues_json, result_ref, created_at, updated_at, finished_at`。输入及配置只存处理所需字段，凭证不落库。为创建人和时间、项目和题号、队列状态和时间建索引。

| 执行状态 status | 业务结论 outcome | 页面与服务端规则 |
| --- | --- | --- |
| queued / running | 空 | 展示实际阶段和候选轮次，禁止导出 |
| succeeded | passed | 当前候选与验题报告一致且完整，允许下载新题、解答及脱敏 JSON、Markdown |
| succeeded | needs_review | 可能没有候选。展示疑点，补充输入或换图后新建任务 |
| succeeded | verification_failed | 明确失败耗尽次数，展示最后候选与对应问题，可主动重新生成 |
| failed | error | 展示脱敏阶段与原因，可重试。若已产生候选，标为未通过，不能导出 |
| canceled | 空 | 终止消费与发布，删除项目后不可再访问关联任务 |

`status` 只表示平台任务是否正常结束。上游 `result.json.status` 对应 `outcome`。上游可能捕获异常并返回 error，不能凭函数返回或存在文件判断成功。

- `plan` 阶段没有候选考点或没有可行方案时转复核，生成次数为零。规划请求首次最多列出 10 个配对，达到长度上限时压缩到最多 6 个配对，重试只选一个方案。
- `result.plan` 对应当前候选。按 `option.added`、`option.supports` 和 `option.insertion` 分别核对新增点、所服务的主考点和插入方式。`verification.plan_check` 核对主考点、必要次考点及新增集合，独立解答提前结束或考点分析有疑点时可为空。新记录用 `audit.scenario_compliant` 表示条件重构及情景是否符合方案。
- `plan.core_relations` 记录 `option.core_method` 概括的核心解法。详情页展示改动类型和重构说明，验题报告展示题面差异及还原原题的检查结果。历史记录缺少这些字段时跳过相应内容。
- 明确失败且仍有次数时，局部错误按 `revision.mode=repair` 修正。题面重复、考点冲突、重构不符合方案或未保留解题要求时用 `rebuild` 重写题面与解答。已因这些问题被拒的题面再次出现时，本轮直接判失败。
- 题面重复或连续出现相同考点冲突时，有备选就换方案，否则在原方案内重写。若审核明确给出 `audit.switch_reason` 却没有备选，则转复核。换方案不沿用旧稿，也不重置三轮上限。新候选一产生就清空上一轮验题报告。

### 拟议 HTTP 契约

路径统一以 `/api/v1` 为前缀。JSON 走 `_json_response` 与 `ApiError`，下载返回文件流。以下均为新增接口。

| 方法与路径 | 请求和响应 |
| --- | --- |
| POST `/paper-projects/{project_id}/question-variants` | 传 `question_id, request_id`，可带已确认的题型。服务端读取对应版本并冻结。返回 `job_id, status` |
| POST `/question-variants` | multipart 提交 `image, request_id`，返回同上 |
| GET `/question-variants` | 分页列出可见历史，可按项目与题号过滤，仅返回摘要 |
| GET `/question-variants/{job_id}` | 返回阶段、结论、当前候选、知识点、验题摘要、问题、轮次及允许动作。缺候选或验题数据时明确返回 null |
| POST `/question-variants/{job_id}/retry` | 新 request_id。原样重跑或提交限于题型、题干、选项、小问的修订，记录父任务和修订来源。换图走上传入口。保留原记录，禁止将候选直接改为已通过 |
| GET `/question-variants/{job_id}/export?format=md` | 仅允许 md、json 且通过服务端发布检查。未通过返回 409。JSON 保留上游核心结构，不返回内部路径和调试记录 |

所有请求先 `_require_user("teacher", "admin")`。项目来源逐次 `_require_project_access`，并核对资源所属项目。独立任务校验创建人或管理员。列表在 SQL 层按同一权限过滤。重试继承原归属，修订不能变更项目、文件引用、模型或验题结论。路由用 `_get_ctx()` 获取服务，前端走 [client.ts](../../frontend/src/api/client.ts)，避免重复鉴权代码。

建议让项目审查响应为每道题附带 `source_hash`，提交时携带 `expected_source_hash`。若预览后题目被修改，服务端返回 409 并提示刷新。已入队的任务仍使用原快照。教师修订原题副本后必须重新分析、生成和验题，不能跳过缺图或多题检查。

### 可靠性与文件边界

1. 由 `AppContext.build()` 组装新服务与仓储。上传用 `_read_uploads` 限制大小并校验单文件、真实格式、像素和可解码性。先准备文件，再在短事务中提交任务和审计。项目快照在事务内核对题目与可用状态。同一用户和 request_id 唯一，同请求重放返回原 ID，内容冲突返回 409。主动再生成使用新 ID。
2. [JobWorker](../../backend/application/job_worker.py) 在已有两类任务旁注册第三个消费者，使用现有线程上限和轮转策略。领取时递增 execution_no，按 job_id、running、execution_no 条件提交。重启取得消费所有权后恢复遗留任务，版本或输入缺失则明确失败。禁止事务内调用模型或写文件。单线程执行长任务仍会延迟其他队列，灰度时测排队时间。
3. 产物隔离在存储根下 `question_variants/<job_id>/run_<execution_no>/attempt-XX/`。执行轮次与同次执行内的候选轮次分开。保留输入快照、各轮候选与核验、最终结果。仅当前执行可发布结果引用。下载通过受控标识和 `LocalFileStorage` 读取，校验任务目录归属。不接受浏览器或模型传入路径。前端使用 MathText，保持 `trust: false`，禁用原始 HTML。
4. [删除项目](../../backend/infrastructure/repositories/paper.py) 时同事务检查关联单题任务，running 返回 409，queued 取消，历史失去项目访问权。单独扩展删除检查，避免把单题任务加入整卷与评分的通用互斥计数。独立图片任务不受项目删除影响。

## 4. 实施顺序与验收

下表每项为一个可验证改动，路径含拟新增文件。先确定任务响应样例，前后端可并行使用同一份样例。各检查点通过后再扩大范围。

| 编号 | 依赖 | 改动范围 | 验收及验证 |
| --- | --- | --- | --- |
| 1 | 无 | `tests/q2q/` 固定输入、四种结论与缺字段样例，记录上游来源 | 离线测试区分无候选、未验题和验题失败。核对上游授权与依赖兼容性 |
| 2 | 1 | `backend/application/question_variant_source.py` 与项目题转换测试 | 编辑后的数学符号、多个小问、正文内选项不丢不重。choice 含糊时不猜。OCR 调用为零 |
| 3 | 1 | `backend/infrastructure/ai/q2q/` 的模型、课程库读取、整式校验及测试，更新所需依赖 | 28 个主题可加载，未知考点、错误等式和超限表达式均有明确结论 |
| 检查点 A | 2、3 | 评审原题快照和结果样例 | 对照两道真实脱敏题，核查公式、小问和考点证据 |
| 4 | 3 | AI profile 适配、分析、规划与生成模块及提示词 | 验证考点编号、跨学期筛选、候选去重排序、规划截断后的精简重试和无方案复核 |
| 5 | 2、4 | 验题模块与提示词、处理流程、离线测试 | 盲解请求仅含新题。检查丢失原考点、改变角色、多加或错加考点均被拦截。区分原稿修订和切换备选，三轮明确失败不触发第四轮，新候选中断不复用旧证据 |
| 6 | 1 | `db.py`、新仓储、项目删除协调及测试 | 新旧库均可初始化。双连接竞争仅一次领取，重复提交幂等，删除与领取互斥 |
| 检查点 B | 5、6 | 离线跑通一次结构化输入到结果 | 对照四种结论，确认没有写入整卷或学生数据 |
| 7 | 5、6 | `question_variant_service.py`、`app_context.py`、`job_worker.py` 及测试 | 模拟重启、晚到结果、连续任务。旧执行不能覆盖当前结果，分析和整卷队列仍能消费 |
| 8 | 7 | Blueprint、`main.py`、项目入口、权限与下载测试 | 提交、查询、重试、导出闭环。跨教师、跨项目、未通过下载均被服务端拒绝 |
| 9 | 1、8 联调 | `api/questionVariants.ts`、`App.tsx`、`QuestionReview.tsx`、详情页及行为测试 | 工作台选题、对照、重试、导出。刷新无重复请求，验证原卷状态、历史下载及学生统计保持不变 |
| 检查点 C | 7–9 | 小范围试用项目题入口 | 人工对照题面、难度与答案，记录通过率、错放原因、耗时、用量及排队等待 |
| 10 | 5、8 | 图片上传、MinerU 适配、Parser 及提示词、测试 | 独立图片无需项目。多题或缺关键图形条件转复核。拒绝无效图片与越权读取 |
| 11 | 9、10 | `AppShell.tsx`、上传与历史页、API 客户端、行为测试 | 图片入口与项目入口共用详情。换图、修订、历史隔离、刷新和下载可用 |
| 检查点 D | 10、11 | 两入口灰度与回退演练 | 关闭新提交后历史仍可访问，原有整卷生成、导出和批改回归通过 |

任务 2、3、6 与前端样例展示可并行。数据库迁移、Worker 接入和真实接口联调依次进行。首个可交付版本到 C，覆盖上游原生图片入口到 D。若教师主要使用截图，可把第 10 项的解析与上传适配提前，与第 2 项并行。

### 实施时的验证命令

从仓库根目录执行。首条测试目录随任务 1 新增。用临时数据库与假模型跑自动化，真实服务评估另行记录。

```powershell
python tools/run_isolated_platform_tests.py tests/q2q
python tools/run_isolated_platform_tests.py tests/platform/test_review_question_consistency.py tests/platform/test_generation_jobs.py tests/platform/test_generation_execution.py tests/platform/test_worker_lifecycle.py tests/platform/test_job_worker_concurrency.py
python tools/run_isolated_platform_tests.py tests/platform/test_project_access_control.py tests/platform/test_upload_and_storage_security.py tests/platform/test_frontend_markdown_security.py tests/platform/test_mineru_extraction.py tests/platform/test_ai_profiles.py
python tools/run_isolated_platform_tests.py tests/platform/test_frontend_question_review.py tests/platform/test_frontend_project_workspace.py tests/platform/test_state_machine.py tests/platform/test_project_state_service.py
python tools/run_isolated_platform_tests.py tests/exam_generator/test_pipeline_and_agents.py tests/exam_generator/test_pdf_export.py tests/platform/test_generated_paper_pdf_refresh.py
npm --prefix frontend run test:behavior
npm --prefix frontend run build
```

**人工验收样例。** 上传包含 `A-2B`、`2A-B` 和指数的单题图片，核对识别结果及 A1-2 考点。将同一题以结构化方式提交时，应跳过 OCR 并保留相同的考点约束。补测一道含多问的题、一张多题截图和一道缺图几何题。故意让模拟模型给出错误解答、仅换人名、仅对调主次考点或引入可绕过的考点，确认这些候选均不可导出。

**待评审的产品选择。** 上述默认值为项目题优先、未通过不可人工强制发布、教师版导出含解答。若需要直接发给学生，另加纯题面导出并测试答案隔离。整卷接入需根据实测耗时、费用与教师复核结果另作决策。
