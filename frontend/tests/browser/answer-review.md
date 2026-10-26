# 参考答案与审查回显浏览器回归

## 环境

在 `frontend` 目录运行 `node tests/browser/fixture-server.mjs`，用真实浏览器打开
`http://127.0.0.1:5187/login`。用户名 `A`，密码任意虚构字符串。
此服务器只使用内存虚构数据，直接服务真实 React 源码；不连接 Flask、SQLite 或模型服务。
结束后用 Ctrl+C 停止服务器。端口可由 `FRONTEND_FIXTURE_PORT` 指定。

## 场景

重置夹具后刷新页面，以清除上一场景的页面查询缓存：

```powershell
Invoke-RestMethod 'http://127.0.0.1:5187/__fixture/reset?scenario=slow'
```

1. 打开 `/projects/paper-a/answers`，确认显示 `Synthetic old answer`。
2. 点击“重新生成”，不刷新页面；生成提示出现，确认按钮暂时不可用。
3. 后端夹具 1.2 秒后完成，页面应在下一轮查询显示 `Synthetic new answer 1`，确认按钮恢复。
4. 用 `scenario=fast` 重置后重复：任务在提交响应前完成，新答案仍必须自动出现。
5. 用 `scenario=failure` 重置后重复：第一轮出现 `Synthetic generation failed`；再次点击生成后出现 `Synthetic new answer 2`。
6. 生成途中点击“工作台”，从 `/__fixture/state` 检查离页后不再持续请求该项目。
7. 用 `scenario=questions` 重置；打开 `/projects/paper-a/review`，点击“编辑题目”，填写
   `Synthetic teacher corrected question` 并“全部确认完成”。点击“返回项目”，再浏览器后退；新正文保持且页面只读。

## 本轮实际结果

2026-09-14，真实 Edge 浏览器验证：慢完成、即时完成、失败后再生成、审题提交后返回均通过。
修复前已复现：后台状态恢复 `review_answers`，页面仍显示旧答案且两个操作按钮均消失。
修复后在同页看到新答案和恢复后的操作按钮。审题截图见 [question-review.png](artifacts/question-review.png)。
最终答案截图见 [answer-review.png](artifacts/answer-review.png)。

夹具只证明前端交互；真实 Flask 生成状态和数据库审题真源由后端回归另行验证。
