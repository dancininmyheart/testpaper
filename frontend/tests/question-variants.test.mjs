import test from "node:test";
import assert from "node:assert/strict";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StaticRouter } from "react-router-dom/server.js";
import { Routes, Route } from "react-router-dom";
import { apiResponse, createTestApp } from "./vite-ssr.mjs";

const h = React.createElement;
function render(Page, path, location, queries) {
  const client = new QueryClient();
  for (const [key, data] of queries) client.setQueryData(key, data);
  try {
    return renderToStaticMarkup(h(QueryClientProvider, { client },
      h(StaticRouter, { location }, h(Routes, null, h(Route, { path, element: h(Page) })))));
  } finally { client.clear(); }
}

test("project variant submission binds reviewed source without sending answers", async (t) => {
  const app = await createTestApp(t);
  const { apiClient } = await app.load("/src/api/client.ts");
  const { submitProjectVariant } = await app.load("/src/api/questionVariants.ts");
  apiClient.defaults.adapter = async (config) => {
    assert.equal(config.url, "/paper-projects/p1/question-variants");
    assert.deepEqual(JSON.parse(config.data), {
      question_id: "Q1", request_id: "req", expected_source_hash: "h", question_type: "多选题",
    });
    return apiResponse(config, { job_id: "v1", status: "queued" });
  };
  const job = await submitProjectVariant("p1", {
    question_id: "Q1", source_hash: "h", reference_answer: "hidden", content: "edited",
  }, "多选题", "req");
  assert.equal(job.job_id, "v1");
});

test("project review offers variants only in eligible states", async (t) => {
  const app = await createTestApp(t);
  const { default: Review } = await app.load("/src/pages/QuestionReview.tsx");
  const view = (status) => render(Review, "/projects/:id/review", "/projects/p/review", [
    [["project", "p"], { status }],
    [["mineru-review", "p"], { questions: [{ question_id: "Q1", content: "测试题", question_type: "choice" }] }],
  ]);
  for (const s of ["review_answers", "ready", "completed", "paper_ready"]) assert.match(view(s), /以题生题/);
  for (const s of ["review_questions", "error", "generating_paper"]) assert.doesNotMatch(view(s), /以题生题/);
});

test("standalone image and revision send only the original image or revised question", async (t) => {
  const app = await createTestApp(t);
  const { apiClient } = await app.load("/src/api/client.ts");
  const { submitImageVariant, retryVariant, listVariants } = await app.load("/src/api/questionVariants.ts");
  const requests = [];
  apiClient.defaults.adapter = async config => {
    requests.push(config);
    return apiResponse(config, { job_id: "v1", status: "queued" });
  };
  const image = new File(["fixture"], "one.png", { type: "image/png" });
  const draft = { type: "填空题", stem: "1 + 1", options: [], subquestions: [] };
  await submitImageVariant(image, "upload");
  await retryVariant("v1", "again");
  await retryVariant("v1", "edit", draft);
  await listVariants(8, 9);
  assert.equal(requests[0].url, "/question-variants");
  assert.equal(requests[0].data.get("image").name, "one.png");
  assert.equal(requests[0].data.get("request_id"), "upload");
  assert.equal(requests[1].url, "/question-variants/v1/retry");
  assert.deepEqual(JSON.parse(requests[1].data), { request_id: "again" });
  assert.deepEqual(JSON.parse(requests[2].data), { request_id: "edit", question: draft });
  assert.deepEqual(requests[3].params, { offset: 8, limit: 9 });
});

test("verify outcome and server permission before exporting even when a candidate exists", async (t) => {
  const app = await createTestApp(t);
  const { default: Detail } = await app.load("/src/pages/QuestionVariantDetail.tsx");
  const question = { type: "解答题", stem: "新题 $x^2$", options: [], subquestions: ["求值"] };
  const job = {
    job_id: "v", source_kind: "project", project_id: "p", question_id: "Q1",
    status: "succeeded", outcome: "passed", attempts: 1, issues: [], can_export: true,
    result: { question, source: { question: { ...question, stem: "原题" } },
      verification: { status: "passed", math_check: { status: "not_applicable", detail: "超出范围" } } },
  };
  const view = (overrides) => render(Detail, "/question-variants/:jobId", "/question-variants/v", [
    [["question-variant", "v"], { ...job, ...overrides }],
  ]);
  assert.match(view({}), /导出 Markdown/);
  assert.match(view({}), /katex/);
  assert.match(view({}), /超出范围/);
  assert.doesNotMatch(view({ can_export: false }), /导出 Markdown/);
  assert.doesNotMatch(view({ can_revise: false }), /修订原题副本/);
  assert.match(view({ can_revise: true, outcome: "needs_review" }), /修订原题副本/);
  for (const outcome of ["needs_review", "verification_failed", "error"]) {
    const markup = view({ outcome, issues: ["<script>"] });
    assert.doesNotMatch(markup, /导出 Markdown|<script>/);
    assert.match(markup, /&lt;script&gt;/);
  }
  assert.doesNotMatch(view({ result: null, status: "running", outcome: null }), /导出 Markdown/);
});
