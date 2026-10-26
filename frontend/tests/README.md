# 前端行为回归

在 `frontend` 目录执行：

```powershell
npm run test:behavior
npm run build
```

测试使用 Node 内置 `node:test` 和已有 Vite SSR，直接加载业务 TS 模块。
HTTP 边界使用真实 axios adapter；缓存测试使用真实 QueryObserver。
每个测试拥有独立 Vite 模块图和内存 localStorage，并在结束后清理；不启动监听端口、连接数据库或调用模型。
本轮在 Node 24.20.0 上验证 32 项通过，未添加依赖。

- `auth-session.test.mjs`：退出撤销、旧请求/初始化/登录竞态与失败初始化恢复。
- `query-cache.test.mjs`：退出及直接换账号清缓存、旧响应不能恢复缓存。
- `report-normalizer.test.mjs`：正误枚举、部分分/二元评分、未评分与冲突候选门控、证据来源。
- `reference-evidence-review.test.mjs`：逐小题来源与审核、绑定展示版本确认、权威空答案不回退旧内容。
- `grading-evidence-review.test.mjs`：真实报告/评分页面、人工改分版本与小题身份、素养估计和未知值、答卷可选考试时间透传。
- `student-learning-evidence.test.mjs`：v2/v3、未知与零值、画像估计隔离、时间来源与模型回退暂停。
- `workspace-generation.test.mjs`：使用真实组件、QueryClient 和 StaticRouter 渲染生成失败页；只有后端允许时显示重试，保留已完成阶段并隐藏重新上传/提取入口。
- [答案/审题浏览器场景](browser/answer-review.md)。
- [批次/账号浏览器场景](browser/task-center.md)。
- [真实 Flask 相似卷生成与重试](browser/generation-flask.md)。
- [学习证据审查与学情浏览器场景](browser/learning-evidence.md)。

答案/批次浏览器场景使用独立的 Vite 内存 API 夹具，真实页面操作和截图已记录在场景文档。
相似卷场景使用隔离 Flask、真实鉴权和任务队列、内置假生成器；它不验证外部模型质量或真实 PDF 排版。
