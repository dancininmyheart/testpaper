# 群体建模与时序建模优化 - 执行命令清单

## 当前状态
✅ 阶段 A0 已完成  
✅ 代码已修复  
⏳ 等待测试验证

---

## 立即执行：测试验证

### 1. 运行单元测试（核心契约）
```bash
cd D:\project\testpaper
python -m pytest tests/modeling/test_portrait_metrics.py -v --tb=short
```

**预期结果**: 22 个测试通过
- TestSkillWeightValidation: 6 个测试
- TestSkillObservation: 2 个测试
- TestLearningScopeCompatibility: 4 个测试
- TestScoringManifestCompatibility: 2 个测试
- TestLearningContextSerialization: 3 个测试
- TestComparisonQualification: 3 个测试
- TestStudentEqualWeightingVsRecordWeighting: 1 个测试 ⭐
- TestSingleVsCumulativeSequence: 1 个测试 ⭐

---

### 2. 运行集成测试（仓储层）
```bash
python -m pytest tests/platform/test_portrait_evidence_queries.py -v --tb=short
```

**预期结果**: 7 个测试通过
- TestProjectApprovedEvidenceBatchQuery: 4 个测试
- TestSubmissionCoverageCounting: 1 个测试
- TestApprovedRevisionByIdSecurity: 2 个测试

---

### 3. 类型检查（可选）
```bash
# 检查类型注解
mypy backend/domain/portraits.py
mypy backend/application/exam_observations.py
mypy backend/infrastructure/repositories/learning_portraits.py

# 或一次性检查
mypy backend/domain/portraits.py backend/application/exam_observations.py backend/infrastructure/repositories/learning_portraits.py
```

**预期结果**: 无类型错误

---

## 如果测试失败

### 调试命令
```bash
# 单个测试
python -m pytest tests/modeling/test_portrait_metrics.py::TestStudentEqualWeightingVsRecordWeighting -v

# 详细输出
python -m pytest tests/modeling/test_portrait_metrics.py -v -s

# 在第一个失败处停止
python -m pytest tests/modeling/test_portrait_metrics.py -x
```

### 常见问题

#### 问题 1: 导入错误
```
ModuleNotFoundError: No module named 'backend'
```

**解决**:
```bash
# 设置 PYTHONPATH
export PYTHONPATH="${PYTHONPATH}:D:/project/testpaper"  # Linux/Mac
set PYTHONPATH=%PYTHONPATH%;D:\project\testpaper       # Windows

# 或使用 -m pytest
python -m pytest tests/...
```

#### 问题 2: Database 未找到
```
ModuleNotFoundError: No module named 'backend.infrastructure.db'
```

**检查**: 确认 `backend/infrastructure/db.py` 存在

#### 问题 3: pytest 未安装
```bash
pip install pytest
```

---

## 下一步：阶段 A1（冻结上下文）

### 任务 1: 扩展数据库 schema
```sql
-- 添加字段到 approved_report_revisions
ALTER TABLE approved_report_revisions 
ADD COLUMN learning_context_json TEXT;

ALTER TABLE approved_report_revisions 
ADD COLUMN context_hash TEXT;
```

### 任务 2: 创建迁移文件
```bash
# 创建新文件
touch backend/infrastructure/migrations/add_learning_context.py
```

**内容**:
```python
def migrate_add_learning_context(db):
    """添加学习画像上下文字段。"""
    db.conn.executescript("""
        ALTER TABLE approved_report_revisions 
        ADD COLUMN learning_context_json TEXT;
        
        ALTER TABLE approved_report_revisions 
        ADD COLUMN context_hash TEXT;
    """)
```

### 任务 3: 在审核流程中冻结上下文
修改 `backend/application/analysis_service.py` 或相关审核代码，在保存审核时：
```python
from backend.domain.portraits import LearningContext, ScoringManifest

# 构建上下文
context = LearningContext(
    student_pk=student_pk,
    subject_key=extract_subject(result),
    skill_namespace="default_v1",
    scoring_manifest=build_manifest(result),
    observed_at=observed_at,
    observed_at_precision="day"
)

# 保存时包含上下文
learning_context_json = context.to_dict()
context_hash = context.compute_hash()
```

---

## 版本控制

### Git 提交
```bash
cd D:\project\testpaper

# 查看变更
git status

# 添加新文件
git add backend/domain/portraits.py
git add backend/application/exam_observations.py
git add backend/application/ports/learning_evidence.py
git add backend/application/group_portrait_service.py
git add backend/infrastructure/repositories/learning_portraits.py
git add tests/modeling/test_portrait_metrics.py
git add tests/platform/test_portrait_evidence_queries.py
git add docs/plans/

# 提交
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

---

## 性能基准测试（阶段 A2）

### 测量 SQL 查询次数
```python
# 创建测试文件
# tests/platform/test_portrait_query_counts.py

def test_batch_query_is_constant_time(portrait_repo, test_db):
    # 插入 N 个学生
    for n in [10, 50, 100, 500]:
        # 清空数据
        test_db.execute("DELETE FROM approved_report_revisions")
        
        # 插入 n 个学生
        for i in range(n):
            insert_student_evidence(test_db, i)
        
        # 计数查询
        query_count = count_queries(lambda: portrait_repo.get_project_approved_evidence(...))
        
        # 应该始终是 1 次查询
        assert query_count == 1, f"Expected 1 query for {n} students, got {query_count}"
```

### 测量响应时间
```python
import time

def test_portrait_performance_budget(portrait_repo, test_db):
    # 插入 500 人 × 50 题的数据
    setup_large_project(test_db, students=500, questions=50)
    
    # 测量
    start = time.time()
    result = portrait_repo.get_project_approved_evidence(project_id="p1", owner_user_id=1)
    elapsed = time.time() - start
    
    # P95 目标 < 1s
    assert elapsed < 1.0, f"Performance budget exceeded: {elapsed:.3f}s"
```

---

## 快速参考

### 文件位置
```
backend/
├── domain/portraits.py                         # 领域模型
├── application/
│   ├── exam_observations.py                    # 观测构建
│   ├── group_portrait_service.py               # 群体服务
│   └── ports/learning_evidence.py              # 证据端口
└── infrastructure/repositories/
    └── learning_portraits.py                   # 证据仓储

tests/
├── modeling/test_portrait_metrics.py           # 单元测试
└── platform/test_portrait_evidence_queries.py  # 集成测试

docs/plans/
├── group-and-temporal-portraits-2026-10-12.md  # 完整设计
├── final-report-A0.md                          # 最终报告
└── COMMANDS.md                                 # 本文件
```

### 关键决策
1. **学生等权**: 50% (不是记录数加权的 74.5%)
2. **单次/累计分离**: 单次差 40pp，累计差 20pp
3. **批量查询**: 单次 JOIN (不是 N+1)

### 测试命令
```bash
# 快速验证
python -m pytest tests/modeling/test_portrait_metrics.py::TestStudentEqualWeightingVsRecordWeighting -v
python -m pytest tests/modeling/test_portrait_metrics.py::TestSingleVsCumulativeSequence -v

# 完整测试
python -m pytest tests/modeling/test_portrait_metrics.py -v
python -m pytest tests/platform/test_portrait_evidence_queries.py -v
```

---

**最后更新**: 2026-10-12  
**状态**: ✅ 阶段 A0 完成，等待测试验证
