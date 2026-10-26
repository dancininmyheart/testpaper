import test from "node:test";
import assert from "node:assert/strict";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Routes, Route } from "react-router-dom";
import { StaticRouter } from "react-router-dom/server.js";
import { createTestApp } from "./vite-ssr.mjs";

test("failed generation exposes a retry only when the server permits it", async (t) => {
  const app = await createTestApp(t);
  const { default: ProjectWorkspace } = await app.load("/src/pages/ProjectWorkspace.tsx");
  const render = (canRetry) => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    client.setQueryData(["project", "p1"], {
      project_id: "p1", title: "Failed generation", status: "error", question_count: 1,
      reference_answer_count: 1, student_count: 0, created_at: "2026-09-14",
      error_message: "Model unavailable", can_retry_generation: canRetry,
    });
    client.setQueryData(["students"], []);
    client.setQueryData(["project-student-runs", "p1"], []);
    try {
      return renderToStaticMarkup(React.createElement(QueryClientProvider, { client },
        React.createElement(StaticRouter, { location: "/projects/p1" },
          React.createElement(Routes, null,
            React.createElement(Route, { path: "/projects/:id", element: React.createElement(ProjectWorkspace) })))));
    } finally { client.clear(); }
  };
  const retryable = render(true);
  assert.match(retryable, /重试生成相似试卷/);
  assert.doesNotMatch(retryable, /MinerU 深度视觉分析|上传文件并保存/);
  assert.doesNotMatch(render(false), /重试生成相似试卷/);
  assert.doesNotMatch(render(undefined), /重试生成相似试卷/);
});
