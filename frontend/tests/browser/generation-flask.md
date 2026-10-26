# 真实 Flask 相似卷生成与重试

2026-09-14，Edge 浏览器与生产前端构建，使用 `python -B tools/run_review_sandbox.py --scenario generation-failed` 在 `127.0.0.1:8021` 验证。
主库、Mastery 库、文件存储均为临时目录；鉴权、HTTP API、数据库、Worker、任务重试和发布均为真实实现。生成器第一次抛出受控异常，第二次输出固定 Markdown/HTML/PDF；不会调用外部模型。

步骤与实测结果：

1. 使用隔离教师账号登录，打开 Synthetic Review Project，进入参考答案审查，点击「全部确认无误」。HTTP 200，项目进入 ready。
2. 返回项目，点击「生成相似试卷」。HTTP 200；后台失败后页面自动显示 `Synthetic generation failure; retry succeeds`。
3. 修复前页面没有重试入口，按钮计数为 0，只有上传界面，见 `artifacts/generation-flask-before.txt`、`generation-flask-failure.png`。
4. 接入 `can_retry_generation` 后重启隔离环境重走步骤 1–2。页面出现「重试生成相似试卷」，见 `generation-flask-retry.txt`、`generation-flask-retry.png`。点击后第二个提交 HTTP 200。
5. 页面自动进入「试卷已生成」，预览显示 `Synthetic exam`、`Compute 1 + 1.`、`Answer: 2.`；没有旧异常。最终构建刷新后不再保留「正在生成」的陈旧提示，见 `generation-flask-final.txt`、`generation-flask-preview.png`。
6. 真实点击「下载 Markdown」和「下载 PDF」，Flask 日志两者均 HTTP 200，页面没有下载错误。浏览器扩展的 download event 等待超时，且安全策略拒绝访问 `edge://downloads/`；因此这里只确认 UI 下载请求与服务端响应，**未确认浏览器文件落盘**，未绕过策略读取浏览器下载记录。

在 PDF 并发刷新修复后，另起隔离 Flask 并使用授权的独立 HTTP 会话重走失败→重试，确认复用同一 job ID、成功状态 `paper_ready`。Markdown 返回 200 / 53 字节，PDF 返回 200 / `application/pdf` / 1366 字节，签名 `%PDF-1.3`、末尾 `%%EOF`。HTTP 返回原文存于 `artifacts/generation-flask-http.md`、`generation-flask-http.pdf`，响应元数据和 SHA-256 存于 `generation-flask-http-verification.json`。这些是独立 HTTP 客户端保存的响应，不代表浏览器文件落盘。

新增回归 `workspace-generation.test.mjs` 在修复前确实失败、修复后通过；它使用真实组件渲染检查重试按钮、错误阶段上传/提取入口，而不是读取源码匹配字符串。最终 `npm run test:behavior` 15 项通过，`npm run build` 通过（已有大 chunk 警告），工作区与 Markdown 静态 pytest 11 项通过。

记录中的重试截图来自第二次验收；随后补充隐藏了失败页的 MinerU 入口，该细节由新增组件回归验证。截图中项目 ID 是隔离环境生成值，重新启动后会变化。

验收后已退出账号，关闭测试页和隔离 Flask；8021 端口没有残留监听。
