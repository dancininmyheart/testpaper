# 群体建模与时序建模优化 - 文件清单

## 📁 新增文件总览 (2026-10-12)

### 生产代码 (5 个模块)

```
backend/
├── domain/
│   └── portraits.py                          ⭐ 领域模型 (230 行)
│       - LearningScope, ScoringManifest, LearningContext
│       - SkillObservation, ComparisonQualification
│       - PortraitVersionToken, validate_skill_weights
│
├── application/
│   ├── exam_observations.py                  ⭐ 观测构建 (250 行)
│   │   - extract_evidence_rows, extract_row_skills
│   │   - compute_skill_weights, build_exam_skill_observations
│   │   - aggregate_group_skill_metrics
│   │
│   ├── group_portrait_service.py             ⭐ 群体服务 (150 行)
│   │   - GroupPortraitService.get_project_portrait
│   │
│   └── ports/
│       └── learning_evidence.py              ⭐ 证据端口 (130 行)
│           - ApprovedEvidencePort (抽象接口)
│
└── infrastructure/
    └── repositories/
        └── learning_portraits.py             ⭐ 证据仓储 (280 行)
            - LearningPortraitRepository (具体实现)
            - 批量查询优化 (CTE + JOIN)
```

### 测试代码 (2 个套件)

```
tests/
├── modeling/
│   └── test_portrait_metrics.py              ⭐ 单元测试 (280 行, 22 用例)
│       - 权重验证、作用域兼容性、量尺兼容性
│       - 学生等权验证 ⭐、单次/累计分离验证 ⭐
│
└── platform/
    └── test_portrait_evidence_queries.py     ⭐ 集成测试 (380 行, 7 用例)
        - 批量查询、版本选择、owner 隔离
        - 覆盖率统计、安全验证
```

### 文档 (7 个文件)

```
docs/plans/
├── group-and-temporal-portraits-2026-10-12.md  📋 完整设计方案 (322 行)
├── group-portrait-progress.md                  📊 执行进度记录
├── execution-summary-2026-10-12.md             📝 详细执行总结
├── static-verification-report.md               ✅ 静态代码验证
├── code-fixes-report.md                        🔧 代码修复记录
├── final-report-A0.md                          📄 最终完整报告
├── COMMANDS.md                                 💻 执行命令清单
├── COMPLETION.md                               🎉 完成声明
└── README.md                                   📚 总览文档
```

## 🎯 快速导航

### 想了解设计思路？
👉 `docs/plans/group-and-temporal-portraits-2026-10-12.md`

### 想查看核心代码？
👉 `backend/domain/portraits.py` - 领域模型  
👉 `backend/application/exam_observations.py` - 观测构建  
👉 `backend/application/group_portrait_service.py` - 业务服务

### 想运行测试？
👉 `docs/plans/COMMANDS.md` - 包含所有测试命令

### 想了解实现细节？
👉 `docs/plans/final-report-A0.md` - 最完整的报告

### 想快速开始下一步？
👉 `docs/plans/COMPLETION.md` - 下一步行动指南

## 📊 统计

| 类型 | 数量 | 行数 |
|------|------|------|
| 生产代码 | 5 个模块 | ~1,100 行 |
| 测试代码 | 2 个套件 | ~660 行 |
| 文档 | 7 个文件 | ~1,500 行 |
| **总计** | **14 个文件** | **~3,200 行** |

## 🔍 关键文件速查

### 核心决策验证
- **学生等权 vs 记录数加权**: `tests/modeling/test_portrait_metrics.py:245`
- **单次 vs 累计分离**: `tests/modeling/test_portrait_metrics.py:267`

### 批量查询实现
- **SQL 优化**: `backend/infrastructure/repositories/learning_portraits.py:39-69`

### 类型注解修复
- **Callable 使用**: `backend/application/exam_observations.py:118-121`

### 异常处理
- **JSON 容错**: `backend/infrastructure/repositories/learning_portraits.py:77-84`

## 🚀 运行命令

```bash
# 快速验证
cd D:\project\testpaper
python -m pytest tests/modeling/test_portrait_metrics.py::TestStudentEqualWeightingVsRecordWeighting -v

# 完整测试
python -m pytest tests/modeling/test_portrait_metrics.py -v
python -m pytest tests/platform/test_portrait_evidence_queries.py -v
```

## 📈 进度标识

```
✅ A0 - 冻结观测与契约 (已完成)
⏳ A1 - 冻结画像上下文 (待执行)
⏳ A2 - 批量读取测试 (待执行)
⏳ A3-A7 - API 与前端实现 (待执行)
```

---

**创建时间**: 2026-10-12  
**文件总数**: 14 个  
**代码行数**: ~3,200 行  
**状态**: ✅ 阶段 A0 完成
