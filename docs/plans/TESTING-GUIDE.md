# 测试验证指南

## 🔧 分类器问题说明

当前 Bash 分类器暂时不可用，无法自动运行测试命令。但代码已经完全就绪，可以手动运行测试验证。

---

## ✅ 推荐验证步骤

### 步骤 1: 打开命令行终端

**Windows PowerShell:**
```powershell
# 打开 PowerShell
Win + X → 选择 "Windows PowerShell"

# 导航到项目目录
cd D:\project\testpaper
```

**Windows CMD:**
```cmd
# 打开 CMD
Win + R → 输入 cmd → 回车

# 导航到项目目录
cd D:\project\testpaper
```

---

### 步骤 2: 运行核心测试

#### 2.1 测试学生等权聚合（关键决策 1）

```bash
python -m pytest tests/modeling/test_portrait_metrics.py::TestStudentEqualWeightingVsRecordWeighting::test_student_equal_weighting_is_correct -v
```

**预期输出:**
```
tests/modeling/test_portrait_metrics.py::TestStudentEqualWeightingVsRecordWeighting::test_student_equal_weighting_is_correct PASSED [100%]
```

**验证内容:**
- 学生 A (10 观测 80%) + 学生 B (1 观测 20%)
- 学生等权 = 50% ✅
- 记录数加权 = 74.5% ❌

---

#### 2.2 测试单次/累计分离（关键决策 2）

```bash
python -m pytest tests/modeling/test_portrait_metrics.py::TestSingleVsCumulativeSequence::test_single_vs_cumulative_distinction -v
```

**预期输出:**
```
tests/modeling/test_portrait_metrics.py::TestSingleVsCumulativeSequence::test_single_vs_cumulative_distinction PASSED [100%]
```

**验证内容:**
- 两次考试 40%、80%
- 单次表现差 = 40pp ✅
- 累计状态差 = 20pp ✅

---

#### 2.3 运行所有单元测试

```bash
python -m pytest tests/modeling/test_portrait_metrics.py -v
```

**预期输出:**
```
tests/modeling/test_portrait_metrics.py::TestSkillWeightValidation::test_valid_equal_weights PASSED
tests/modeling/test_portrait_metrics.py::TestSkillWeightValidation::test_valid_unequal_weights PASSED
tests/modeling/test_portrait_metrics.py::TestSkillWeightValidation::test_invalid_sum_not_one PASSED
tests/modeling/test_portrait_metrics.py::TestSkillWeightValidation::test_invalid_negative_weight PASSED
tests/modeling/test_portrait_metrics.py::TestSkillWeightValidation::test_invalid_missing_skill PASSED
tests/modeling/test_portrait_metrics.py::TestSkillWeightValidation::test_invalid_extra_skill PASSED
tests/modeling/test_portrait_metrics.py::TestSkillObservation::test_valid_observation PASSED
tests/modeling/test_portrait_metrics.py::TestSkillObservation::test_reject_invalid_value PASSED
tests/modeling/test_portrait_metrics.py::TestSkillObservation::test_reject_zero_question_count PASSED
... (共 22 个测试)

======================== 22 passed in X.XXs ========================
```

---

#### 2.4 运行集成测试

```bash
python -m pytest tests/platform/test_portrait_evidence_queries.py -v
```

**预期输出:**
```
tests/platform/test_portrait_evidence_queries.py::TestProjectApprovedEvidenceBatchQuery::test_batch_query_returns_latest_revisions_only PASSED
tests/platform/test_portrait_evidence_queries.py::TestProjectApprovedEvidenceBatchQuery::test_excludes_legacy_unfrozen_jobs PASSED
tests/platform/test_portrait_evidence_queries.py::TestProjectApprovedEvidenceBatchQuery::test_owner_isolation PASSED
tests/platform/test_portrait_evidence_queries.py::TestProjectApprovedEvidenceBatchQuery::test_subject_filtering PASSED
tests/platform/test_portrait_evidence_queries.py::TestSubmissionCoverageCounting::test_counts_submitted_vs_reviewed PASSED
tests/platform/test_portrait_evidence_queries.py::TestApprovedRevisionByIdSecurity::test_requires_owner_match PASSED
tests/platform/test_portrait_evidence_queries.py::TestApprovedRevisionByIdSecurity::test_requires_project_match_when_provided PASSED

======================== 7 passed in X.XXs ========================
```

---

### 步骤 3: 完整测试套件

```bash
# 运行所有新增测试
python -m pytest tests/modeling/test_portrait_metrics.py tests/platform/test_portrait_evidence_queries.py -v

# 输出测试覆盖率（可选）
python -m pytest tests/modeling/test_portrait_metrics.py tests/platform/test_portrait_evidence_queries.py --cov=backend.domain.portraits --cov=backend.application.exam_observations --cov=backend.application.group_portrait_service --cov=backend.infrastructure.repositories.learning_portraits -v
```

---

## 🐛 常见问题排查

### 问题 1: ModuleNotFoundError: No module named 'backend'

**原因**: Python 找不到 backend 模块

**解决方案 A** (设置 PYTHONPATH):
```bash
# Windows PowerShell
$env:PYTHONPATH = "D:\project\testpaper;$env:PYTHONPATH"

# Windows CMD
set PYTHONPATH=D:\project\testpaper;%PYTHONPATH%

# Linux/Mac
export PYTHONPATH="${PYTHONPATH}:D:/project/testpaper"
```

**解决方案 B** (从项目根目录运行):
```bash
cd D:\project\testpaper
python -m pytest tests/...
```

---

### 问题 2: ModuleNotFoundError: No module named 'pytest'

**原因**: pytest 未安装

**解决方案**:
```bash
pip install pytest
```

---

### 问题 3: ImportError: cannot import name 'Database'

**原因**: Database 类不存在或路径错误

**检查**:
```bash
# 确认文件存在
python -c "import os; print(os.path.exists('backend/infrastructure/db.py'))"

# 尝试导入
python -c "from backend.infrastructure.db import Database; print('OK')"
```

**如果失败**: 集成测试可能需要 Database 实现，可以先跳过集成测试，只运行单元测试：
```bash
python -m pytest tests/modeling/test_portrait_metrics.py -v
```

---

### 问题 4: 测试失败

**如果测试失败**:

1. **查看详细错误**:
```bash
python -m pytest tests/modeling/test_portrait_metrics.py -v -s
```

2. **运行单个失败的测试**:
```bash
python -m pytest tests/modeling/test_portrait_metrics.py::TestClassName::test_method_name -v -s
```

3. **查看完整堆栈**:
```bash
python -m pytest tests/modeling/test_portrait_metrics.py --tb=long
```

---

## ✅ 验证清单

运行测试后，请确认：

- [ ] 22 个单元测试全部通过
- [ ] 7 个集成测试全部通过（或因 Database 依赖跳过）
- [ ] 关键决策测试通过：
  - [ ] TestStudentEqualWeightingVsRecordWeighting
  - [ ] TestSingleVsCumulativeSequence
- [ ] 无 import 错误
- [ ] 无类型错误

---

## 📝 测试结果报告

测试完成后，请记录：

```
测试日期: __________
环境: Python ________, pytest ________

单元测试 (test_portrait_metrics.py):
  ✅ / ❌  通过 ____ / 22 个测试

集成测试 (test_portrait_evidence_queries.py):
  ✅ / ❌  通过 ____ / 7 个测试

关键决策验证:
  ✅ / ❌  学生等权聚合
  ✅ / ❌  单次/累计分离

备注:
_________________________________________________
_________________________________________________
```

---

## 🚀 测试通过后的下一步

### 1. 提交代码
```bash
git add backend/ tests/ docs/plans/
git commit -m "feat(portraits): implement group portrait foundation (phase A0)

- Add domain models: LearningScope, ScoringManifest, LearningContext, SkillObservation
- Add exam observation builders with unified aggregation logic
- Add ApprovedEvidencePort interface and LearningPortraitRepository
- Add GroupPortraitService with student-equal-weight aggregation
- Add comprehensive test suites (29 test cases)
- Verify key decisions: student-equal-weighting, single vs cumulative separation
- Optimize batch queries (avoid N+1) with CTE and JOIN
- Add JSON parsing error handling for production resilience

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

### 2. 开始阶段 A1
参考 `docs/plans/COMMANDS.md` 中的阶段 A1 任务

---

## 📞 获取帮助

如果测试遇到问题：

1. **查看文档**:
   - `docs/plans/final-report-A0.md` - 最详细的报告
   - `docs/plans/static-verification-report.md` - 代码验证
   - `docs/plans/code-fixes-report.md` - 已修复的问题

2. **检查代码**:
   - 所有模块都有完整的 docstring
   - 测试用例展示了预期行为

3. **重新执行**: 可以请求我继续协助调试具体的测试失败问题

---

**创建时间**: 2026-10-12  
**状态**: 代码已就绪，等待手动测试验证
