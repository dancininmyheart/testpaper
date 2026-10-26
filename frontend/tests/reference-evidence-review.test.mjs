import test from "node:test";
import assert from "node:assert/strict";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Routes, Route } from "react-router-dom";
import { StaticRouter } from "react-router-dom/server.js";
import { createTestApp, apiResponse } from "./vite-ssr.mjs";

test("reference approval sends the exact displayed manifest and still supports legacy responses", async (t) => {
  const app = await createTestApp(t);
  const { apiClient } = await app.load("/src/api/client.ts");
  const { approveReferenceAnswers } = await app.load("/src/api/projects.ts");
  const bodies = [];
  apiClient.defaults.adapter = async (config) => { bodies.push(config.data ? JSON.parse(config.data) : null); return apiResponse(config, { status: "ready" }); };
  await approveReferenceAnswers("p", "displayed-manifest-v1");
  await approveReferenceAnswers("p");
  assert.deepEqual(bodies, [{ expected_manifest_hash: "displayed-manifest-v1" }, null]);
});

test("reference review renders both sibling subanswers with their own origin and review state", async (t) => {
  const app = await createTestApp(t);
  const { default: AnswerReview } = await app.load("/src/pages/AnswerReview.tsx");
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  t.after(() => client.clear());
  client.setQueryData(["project", "p"], { status: "review_answers" });
  client.setQueryData(["review", "p"], {
    reference_manifest_hash: "manifest-v1", questions: [{ question_id: "Q1", question_no: "1", content: "共享大题", reference_answer: { answer_text: "旧父题答案" } }],
    reference_answers: [
      { question_id: "Q1", sub_question_id: "a", answer_text: "第一小题答案", reference_source: "uploaded", review_status: "approved", content_hash: "a1" },
      { question_id: "Q1", sub_question_id: "b", answer_text: "第二小题答案", reference_source: "generated_fallback", review_status: "pending", content_hash: "b1" },
    ],
  });
  const html = renderToStaticMarkup(React.createElement(QueryClientProvider, { client },
    React.createElement(StaticRouter, { location: "/projects/p/answers" },
      React.createElement(Routes, null,
        React.createElement(Route, { path: "/projects/:id/answers", element: React.createElement(AnswerReview) })))));
  for (const label of ["第一小题答案", "第二小题答案", "上传答案提取", "AI 补齐", "已审核", "待审核"]) assert.ok(html.includes(label), label);
  assert.doesNotMatch(html, /旧父题答案/);
});

test("an authoritative empty manifest never resurrects a stale legacy answer", async (t) => {
  const app = await createTestApp(t);
  const { default: AnswerReview } = await app.load("/src/pages/AnswerReview.tsx");
  const client = new QueryClient();
  t.after(() => client.clear());
  client.setQueryData(["project", "p"], { status: "review_answers" });
  client.setQueryData(["review", "p"], { reference_manifest_hash: null, reference_answers: [],
    questions: [{ question_id: "Q1", reference_answer: { answer_text: "已经失效的旧答案" } }] });
  const html = renderToStaticMarkup(React.createElement(QueryClientProvider, { client },
    React.createElement(StaticRouter, { location: "/projects/p/answers" }, React.createElement(Routes, null,
      React.createElement(Route, { path: "/projects/:id/answers", element: React.createElement(AnswerReview) })))));
  assert.doesNotMatch(html, /已经失效的旧答案|全部确认无误/);
  assert.match(html, /尚未生成参考答案/);
});
