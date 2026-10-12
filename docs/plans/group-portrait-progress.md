"""优化方案执行进度记录。

记录阶段 A0（冻结观测与契约）的完成情况。
"""

# 阶段 A0: 冻结观测与契约 - 已完成

## 已创建文件

1. **backend/domain/portraits.py** ✅
   - LearningScope: 学习作用域（学科、知识点定义版本）
   - ScoringManifest: 评分量尺快照
   - LearningContext: 冻结的学习画像上下文
   - SkillObservation: 单次知识点观测
   - ComparisonQualification: 比较资格判断
   - PortraitVersionToken: 版本令牌
   - validate_skill_weights: 权重验证函数

2. **backend/application/exam_observations.py** ✅
   - extract_evidence_rows: 展开小题、去父题、去重评分点
   - extract_row_skills: 提取知识点 ID
   - compute_skill_weights: 计算权重分配（优先 skill_weights，回退等分）
   - build_exam_skill_observations: 构建考试级观测
   - aggregate_group_skill_metrics: 学生等权群体聚合

3. **backend/application/ports/learning_evidence.py** ✅
   - ApprovedEvidencePort: 已审核证据读取接口
   - get_project_approved_evidence: 项目批量读取
   - get_student_approved_timeline: 学生时间线
   - get_approved_revision_by_id: 单个证据下钻
   - count_project_submission_coverage: 覆盖率统计

4. **backend/application/group_portrait_service.py** ✅
   - GroupPortraitService: 群体画像服务
   - get_project_portrait: 项目群体画像生成

5. **backend/infrastructure/repositories/learning_portraits.py** ✅
   - LearningPortraitRepository: 证据仓储实现
   - 批量查询优化（避免 N+1）
   - owner 隔离
   - legacy_unfrozen 排除

6. **tests/modeling/test_portrait_metrics.py** ✅
   - TestSkillWeightValidation: 权重验证测试
   - TestSkillObservation: 观测验证测试
   - TestLearningScopeCompatibility: 作用域兼容性测试
   - TestScoringManifestCompatibility: 量尺兼容性测试
   - TestLearningContextSerialization: 上下文序列化测试
   - TestComparisonQualification: 比较资格测试
   - TestStudentEqualWeightingVsRecordWeighting: 学生等权 vs 记录数加权验证
   - TestSingleVsCumulativeSequence: 单次 vs 累计分离验证

## 核心决策验证

### 1. 学生等权 vs 记录数加权 ✅
```python
# 场景：学生 A (10 观测, 80%) vs 学生 B (1 观测, 20%)
# 记录数加权: ~74.5%
# 学生等权: 50%
# 决策：采用学生等权（教师关心"多少学生需要帮助"）
```

### 2. 单次表现 vs 累计状态分离 ✅
```python
# 场景：两次考试 40%、80%
# 单次表现差: 40 个百分点
# 累计状态: 第一点 40%，第二点 60%
# 累计状态差: 20 个百分点
# 决策：明确分离，不混淆语义
```

### 3. 统一观测构建 ✅
- 父子题去重
- skill_weights 优先，回退等分
- 混合量尺策略标记
- 明确零分 vs 缺失

## 下一步

### 阶段 A1: 冻结画像上下文（待执行）
- 扩展 approved_report_revisions schema
- 添加 learning_context_json 和 context_hash 字段
- 编写 schema 迁移
- 在审核时冻结上下文

### 阶段 A2: 批量读取正式证据测试（待执行）
- 编写 test_portrait_evidence_queries.py
- 验证批量查询性能（无 N+1）
- 验证 owner 隔离
- 验证 legacy_unfrozen 排除

### 阶段 A3-A7: 继续实施
- A3: 群体聚合服务测试
- A4: 项目画像 API 路由
- A5: 群体页面首版
- A6: 精确审核证据 API
- A7: 审核证据下钻页面

## 预期验收

运行测试验证核心契约：
```bash
python -m pytest tests/modeling/test_portrait_metrics.py -v
```

预期通过：
- 权重验证规则 ✅
- 观测值范围校验 ✅
- 作用域兼容性判断 ✅
- 量尺兼容性判断 ✅
- 上下文序列化/反序列化 ✅
- 学生等权 vs 记录数加权对比 ✅
- 单次 vs 累计序列分离 ✅

## 技术债务

1. PortraitVersionToken.parse 需要完整实现（当前占位）
2. GroupPortraitService.get_project_portrait 的 exam_overview 完整评分判断待补充
3. LearningPortraitRepository 需要索引优化建议
4. 前端 TypeScript 类型定义待同步

## 时间估算

- 阶段 A0（已完成）: ~2 天
- 阶段 A1（schema 迁移）: ~1 天
- 阶段 A2（测试补充）: ~1 天
- 阶段 A3-A4（API 实现）: ~2 天
- 阶段 A5-A7（前端实现）: ~2-3 天
- **总计**: ~8-9 天（符合预估的 6-8 周中的首个模块）
