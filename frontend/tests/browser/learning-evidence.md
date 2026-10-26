# 学习证据浏览器验收

2026-09-14，在真实 Edge 页面操作真实 React 源码，API 使用内存合成夹具，无主库、Mastery 库或外部模型。启动命令：

```powershell
cd frontend
node tests/browser/learning-fixture-server.mjs
```

地址 `http://127.0.0.1:5188/login`，任意测试账号密码。测试控制接口仅存在于此夹具，浏览器中的登录、确认、改分均由可见页面交互完成。截图位于 [artifacts](artifacts/)，请求正文记录为 [learning-api-evidence.json](artifacts/learning-api-evidence.json)。该记录不含认证正文或令牌。

## 已执行场景

1. `/projects/learning/answers`：同一 Q1 的 a/b 小题显示各自答案、上传/AI 补全来源与待审/冲突状态。通过 `GET /__fixture/change-reference` 模拟并发修改，提交 `manifest-1` 返回 409，页面提示冲突并刷新到 v2；再次确认发送 `manifest-2` 成功。证据：[参考版本冲突](artifacts/learning-reference-conflict.png)。
2. `/projects/learning/scoring/job-learning`：missing、ungradable、待审冲突均未计分，只有已审部分分参与总分，初始为 `2/5`。展开人工改分，a/b 的候选得分均为空。b 填 `6/5` 时显示数值范围错误，API 日志没有非法改分请求。
3. b 改 `2/5`，通过 `GET /__fixture/change-result` 制造竞争修改；发送旧 `result-1` 返回 409，输入仍保留为 2，兄弟小题 a 为空。点击“放弃未提交改分并重新载入”，重新填入后发送 `result-2`，仅包含 `{question_id:Q1,sub_question_id:b,score:2,max_score:5}`。成功后总分 `4/10`、b 为人工裁决/部分正确、a 仍未评分、Q2 仍待审。证据：[冲突保留输入](artifacts/learning-score-conflict.png)、[部分得分发布](artifacts/learning-score-approved.png)。该截图是在成功文案进一步收敛为“评分已发布，审核证据已保存。”之前拍摄；改分行为未改变。
4. `/students/S1` 默认 unknown：主指标为“证据不足”，95% 画像估计单独显示，不进入优势项；单次未知发生时间不画趋势、不造零分。证据：[未知学情](artifacts/learning-student-unknown.png)。
5. `GET /__fixture/student?scenario=measured` 后重新载入：实测 0% 保留，显示 2 次考试/4 题/不确定性未校准；覆盖或量尺变化显示不可比较，后台候选 delta `0.4` 不显示为 `+40%`。证据：[真实零分](artifacts/learning-student-zero.png)。
6. `scenario=v2` 重新载入：70% 正常显示并标明历史口径；不填造置信度。证据：[v2 兼容](artifacts/learning-student-v2.png)。
7. `scenario=paused`：v3 模型回退后显示暂停横幅，解释最近核验快照和保留的新审核证据。证据：[暂停快照](artifacts/learning-student-paused.png)。

## 自动化检查与边界

- `npm run test:behavior`：32 passed。覆盖真实 TS/React SSR/axios/QueryObserver；新增行为先失败后修复，含可选考试时间表单透传。
- `npm run build`：通过；仍有既有的大于 500 kB 主包提示，本任务未宣称改善打包性能。
- 根目录 `python tools/run_isolated_platform_tests.py tests/platform/test_frontend_report_view.py tests/platform/test_frontend_students.py -q`：9 passed。
- `git diff --check -- frontend/src frontend/tests frontend/package.json`：通过，仅 Git 行尾转换提示。

受控 API 浏览器验证不替代 Flask 的事务、鉴权、队列、算法回归；真实后端验证由后端任务负责。本轮浏览器错误日志仅见第三方扩展 injector 超时，没有应用异常。结束关闭所建页面并停止夹具进程。
