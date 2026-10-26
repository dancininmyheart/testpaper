# 会话与批次轮询浏览器回归

先按 [答案回归环境](answer-review.md) 启动隔离服务器并以 A 登录。

## 批次轮询

1. 请求 `/__fixture/reset?scenario=batches`，打开 `/tasks`。
2. 列表共有 20 批次：batch-00 运行中，batch-01 排队，batch-02 失败，其余 17 批成功。
3. 初载允许 1 次列表与 20 次详情；随后每 3 秒仅 batch-00、batch-01 各请求一次。
4. 请求 `/__fixture/fail-next?path=/api/v1/analysis/batches/batch-00` 制造下一次 503；另一活动批次仍继续更新，失败请求自动重试恢复。
5. 点击 batch-02 的“重试失败项”：仅此批次立即刷新，恢复轮询；其他终态批次不请求。
6. 取消该批次后轮询停止。点击“工作台”，持续观察请求计数，应不再增加批次请求。
7. “刷新任务列表”属于显式刷新，可刷新全部详情，不计入稳定轮询预算。

请求轨迹可读取：

```powershell
$state = (Invoke-RestMethod 'http://127.0.0.1:5187/__fixture/state').data
$state.requests | Where-Object { $_.path -like '/api/v1/analysis/batches*' } |
  Group-Object path | Select-Object Name, Count
```

## 会话与后退

1. A 打开 `/reports/paper-a`，确认显示 `Synthetic project A`、`student-A`。
2. 点击“工作台”再“退出”；登录 B，工作台仅显示 `Synthetic project B`。
3. 浏览器后退到登录页，再后退到 A 报告地址；侧栏保持 B，A 报告接口返回 403，页面不出现 A 的报告内容。
4. 服务端撤销与旧 401/旧初始化/旧登录竞态由 `npm run test:behavior` 的真实 axios 测试补充覆盖。

## 本轮实际结果

2026-09-14，真实 Edge 验证通过。

- 修复前：观察 30 轮，列表与每个详情端点均请求 30 次，一轮 21 次。
- 修复后：一个观察窗口内列表 1 次、18 个终态详情各 1 次、两活动详情各 15 次；热轮询每轮 2 次。
- 单批次一次失败后恢复；重试失败批次进入排队并恢复轮询，取消后停止。
- 离页前后两次读取批次总请求数均为 121。
- B 后退到 A 报告地址未显示 A 的缓存，截图见 [account-isolation.png](artifacts/account-isolation.png)。

最终请求轨迹保存于 [batch-requests.json](artifacts/batch-requests.json)。这些是请求次数验证，不是生产延迟/吞吐基准。
最终版本另一次记录中两活动详情各 23 次，列表及每个终态详情仍各 1 次；页面见 [task-center.png](artifacts/task-center.png)。
真实上传、单任务模型分析和后端资源授权的完整链路需与后端隔离环境另行联调。
