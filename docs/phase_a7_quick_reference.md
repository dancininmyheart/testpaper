# Phase A7 快速参考

## API 端点

### 1. 群体画像
```http
GET /api/projects/{project_id}/portrait?subject_key=math
Authorization: Bearer {token}
```

**响应**:
```json
{
  "ok": true,
  "data": {
    "project_id": "proj_xxx",
    "skill_metrics": [
      {
        "skill_id": "algebra",
        "skill_name": "代数",
        "mean_value": 0.75,
        "std_value": 0.15,
        "student_count": 30,
        "risk_level": "medium"
      }
    ],
    "coverage": {
      "reviewed_student_count": 30,
      "total_students": 35,
      "review_coverage_ratio": 0.857
    }
  }
}
```

### 2. 学生列表
```http
GET /api/projects/{project_id}/students
Authorization: Bearer {token}
```

**响应**:
```json
{
  "ok": true,
  "data": {
    "project_id": "proj_xxx",
    "students": [
      {
        "revision_id": 123,
        "student_id": "student001",
        "total_score": 85.0,
        "max_score": 100.0,
        "score_rate": 85.0,
        "reviewed_at": "2026-10-13T10:00:00Z"
      }
    ],
    "total_count": 30
  }
}
```

### 3. 证据详情
```http
GET /api/portraits/evidence/{revision_id}
Authorization: Bearer {token}
```

**响应**:
```json
{
  "ok": true,
  "data": {
    "revision_id": 123,
    "student_id": "student001",
    "project_id": "proj_xxx",
    "learning_context": {
      "subject_key": "math",
      "skill_namespace": "v1",
      "observed_at": "2026-10-13T10:00:00Z"
    },
    "evidence_rows": [
      {
        "question_id": "q1",
        "skills": ["algebra", "equations"],
        "student_score": 8.0,
        "max_score": 10.0,
        "student_answer": "x = 5",
        "correct_answer": "x = 5",
        "judgement": "完全正确"
      }
    ]
  }
}
```

## 前端路由

| 路由 | 组件 | 用途 |
|------|------|------|
| `/projects/:id/portrait` | GroupPortraitPage | 群体画像 |
| `/projects/:id/students` | ProjectStudentsPage | 学生列表 |
| `/evidence/:revisionId` | EvidenceDetailPage | 证据详情 |

## 数据库表

### approved_report_revisions
```sql
CREATE TABLE approved_report_revisions (
    revision_id INTEGER PRIMARY KEY,
    job_id TEXT,
    project_id TEXT,
    student_id TEXT,
    student_pk INTEGER,
    owner_user_id INTEGER,
    evidence_json TEXT,           -- JSON array of evidence rows
    learning_context_json TEXT,   -- LearningContext serialized
    reviewed_at TEXT,
    observed_at TEXT,
    FOREIGN KEY (student_pk) REFERENCES students(id)
);
```

### students
```sql
CREATE TABLE students (
    id INTEGER PRIMARY KEY,
    student_id TEXT UNIQUE,
    name TEXT,
    grade TEXT,
    created_by INTEGER,
    FOREIGN KEY (created_by) REFERENCES users(id)
);
```

## 测试命令

```bash
# 运行所有群体画像 API 测试
python -m pytest tests/platform/test_group_portrait_routes.py -v

# 运行单个测试
python -m pytest tests/platform/test_group_portrait_routes.py::TestEvidenceDetailAPI::test_get_evidence_detail_success -v

# 查看详细输出
python -m pytest tests/platform/test_group_portrait_routes.py -v -s
```

## 开发工作流

### 添加新的证据字段

1. **更新数据库 schema**（如果需要）
2. **更新 LearningContext 或 EvidenceRow 模型**
   - `backend/domain/portraits.py`
3. **更新 API 响应**
   - `backend/api/routers/group_portraits.py`
4. **更新前端类型**
   - `frontend/src/api/types.ts`
5. **更新前端 UI**
   - `frontend/src/pages/EvidenceDetailPage.tsx`
6. **添加测试**
   - `tests/platform/test_group_portrait_routes.py`

### 添加新的 API 端点

1. **在 Blueprint 中添加路由**
   ```python
   @bp.get("/api/new-endpoint")
   def new_endpoint():
       ctx = _get_ctx()
       user, _token = _require_user()
       # 实现逻辑
       return _json_response(result)
   ```

2. **添加测试**
   ```python
   def test_new_endpoint_success(client, auth_headers):
       headers, user_id = auth_headers
       response = client.get("/api/new-endpoint", headers=headers)
       assert response.status_code == 200
   ```

3. **添加前端 API 客户端**
   ```typescript
   export async function getNewData(): Promise<NewDataType> {
     return apiClient.get('/new-endpoint');
   }
   ```

## 常见问题

### Q: 为什么测试中数据库查询返回空结果？
A: 确保 Flask app 的 context 使用了测试的 `temp_db` 实例：
```python
ctx = app.config["ctx"]
ctx.db = temp_db
```

### Q: LearningContext 反序列化失败？
A: 确保 `learning_context_json` 包含所有必需字段：
- `student_pk`
- `observed_at`
- `observed_at_precision`
- 完整的 `scoring_manifest`

### Q: 前端导入组件失败？
A: 检查导出方式：
- 命名导出：`export const Component = ...` → `import { Component } from ...`
- 默认导出：`export default Component` → `import Component from ...`

### Q: API 返回 401？
A: 确保请求头包含有效的 Bearer token：
```typescript
headers: {
  'Authorization': `Bearer ${token}`
}
```

## 性能优化 Tips

1. **使用 CTE 避免 N+1 查询**
   ```sql
   WITH latest_revisions AS (
       SELECT student_pk, MAX(revision_id) as max_id
       FROM approved_report_revisions
       GROUP BY student_pk
   )
   SELECT * FROM approved_report_revisions ar
   JOIN latest_revisions lr ON ar.revision_id = lr.max_id;
   ```

2. **前端懒加载大数据**
   ```typescript
   const [page, setPage] = useState(1);
   const { data } = useQuery(['evidence', page], () => 
     getEvidence({ limit: 20, offset: (page - 1) * 20 })
   );
   ```

3. **缓存群体画像计算结果**
   - 使用 `version_token` 进行客户端缓存
   - 考虑 Redis 缓存热门项目

## 相关文档

- [Phase A7 完成报告](./phase_a7_completion.md)
- [六边形架构文档](../CLAUDE.md)
- [API 认证文档](../backend/api/README.md)
