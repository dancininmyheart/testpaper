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

test("variant page explains retained and additional knowledge requirements", async (t) => {
  const app = await createTestApp(t);
  const { default: Page } = await app.load("/src/pages/QuestionVariants.tsx");
  const markup = render(Page, "/question-variants", "/question-variants", []);
  assert.match(markup, /保留原题至少一个主考点/);
  assert.match(markup, /新增至少一个解题必需的关联考点/);
  assert.match(markup, /难度基本稳定/);
});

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
  const draft = { type: "填空题", stem: "如图，线段 AB 的长度为 3，求 BC。", options: [], subquestions: [] };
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

test("project figures use authenticated blob requests scoped to job and figure index", async (t) => {
  const app = await createTestApp(t);
  const { apiClient, configureAuth } = await app.load("/src/api/client.ts");
  const { getVariantFigure } = await app.load("/src/api/questionVariants.ts");
  configureAuth(() => ({ token: "test", authEpoch: 1 }), () => {});
  const blob = new Blob(["figure"], { type: "image/png" });
  apiClient.defaults.adapter = async config => {
    assert.equal(config.url, "/question-variants/v1/figures/2");
    assert.equal(config.responseType, "blob");
    assert.equal(config.headers.Authorization, "Bearer test");
    return { ...apiResponse(config, null), data: blob };
  };
  assert.equal(await getVariantFigure("v1", 2), blob);
});

test("figure checks keep diagrams visible during review and distinguish the three outcomes", async (t) => {
  const app = await createTestApp(t);
  const { default: Detail } = await app.load("/src/pages/QuestionVariantDetail.tsx");
  const view = (figure_check) => render(Detail, "/question-variants/:jobId", "/question-variants/v", [
    [["question-variant", "v"], {
      job_id: "v", source_kind: "project", project_id: "p", question_id: "Q1",
      status: figure_check ? "succeeded" : "running", stage: "figure_check",
      project_figure_urls: ["/api/v1/question-variants/v/figures/0", "https://invalid.test/secret"],
      can_revise: true, issues: [], result: figure_check ? {
        source: { question: { type: "解答题", stem: "如图，求角度。", options: [], subquestions: [] } },
        figure_check: { conditions: [], issues: [], ...figure_check },
      } : null,
    }],
  ]);
  const running = view(null);
  assert.match(running, /核对图形条件/);
  assert.match(running, /原题配图 1/);
  assert.match(running, /原题配图 2/);
  assert.doesNotMatch(running, /invalid.test/);
  assert.match(view({ status: "text_sufficient" }), /文字条件已足够/);
  const supplemented = view({ status: "supplemented", conditions: ["垂直关系 $AB \\perp BC$"] });
  assert.match(supplemented, /从配图补充的条件/);
  assert.match(supplemented, /垂直关系/);
  assert.match(supplemented, /katex/);
  const review = view({ status: "needs_review", issues: ["角度标注模糊"] });
  assert.match(review, /角度标注模糊/);
  assert.match(review, /补充缺失的图形条件/);
});

test("resolved OCR warnings stay collapsed under the source and separate from blocking issues", async (t) => {
  const app = await createTestApp(t);
  const { default: Detail } = await app.load("/src/pages/QuestionVariantDetail.tsx");
  const original = { type: "填空题", stem: "化简 1/2024", options: [], subquestions: [] };
  const view = (warnings, issues = []) => render(Detail, "/question-variants/:jobId", "/question-variants/v", [
    [["question-variant", "v"], {
      job_id: "v", source_kind: "image", status: "succeeded", issues,
      outcome: issues.length ? "needs_review" : "passed", can_export: !issues.length,
      result: { source: { question: original }, warnings,
        question: issues.length ? null : { ...original, stem: "化简 1/2025" } },
    }],
  ]);
  const warnings = ["已将 2 0 2 4 合并为 2024", "题号已恢复为 09"];
  const passed = view(warnings);
  assert.match(passed, /验题通过.*导出 Markdown/s);
  assert.match(passed, /化简 1\/2024.*已自动处理的识别提示.*化简 1\/2025/s);
  const details = passed.match(/<details[^>]*><summary[^>]*>已自动处理的识别提示.*?<\/details>/s)?.[0];
  assert.ok(details);
  assert.doesNotMatch(details, /<details[^>]*\bopen\b/);
  for (const warning of warnings) assert.ok(details.includes(warning));
  assert.doesNotMatch(passed, /待复核|已将.*<\/header>/s);
  const review = view(warnings, ["无法确认分母符号"]);
  assert.match(review, /待复核.*无法确认分母符号.*<\/header>.*已自动处理的识别提示/s);
  assert.doesNotMatch(review, /导出 Markdown/);
  assert.doesNotMatch(view([]), /已自动处理的识别提示/);
  assert.doesNotMatch(view(undefined), /已自动处理的识别提示/);
});

test("verify outcome and server permission before exporting even when a candidate exists", async (t) => {
  const app = await createTestApp(t);
  const { default: Detail } = await app.load("/src/pages/QuestionVariantDetail.tsx");
  const question = { type: "解答题", stem: "新题 $x^2$", options: [], subquestions: ["求值"] };
  const job = {
    job_id: "v", source_kind: "project", project_id: "p", question_id: "Q1",
    status: "succeeded", outcome: "passed", attempts: 1, issues: [], can_export: true,
    result: { question, source: { question: { ...question, stem: "原题" } },
      verification: { status: "passed", math_check: { status: "not_applicable", detail: "超出范围" },
        audit: { answers_equivalent: true, solution_valid: true, scenario_changed: true,
          conditions_complete: true, demand_preserved: true } } },
  };
  const view = (overrides) => render(Detail, "/question-variants/:jobId", "/question-variants/v", [
    [["question-variant", "v"], { ...job, ...overrides }],
  ]);
  assert.match(view({}), /导出 Markdown/);
  assert.match(view({}), /katex/);
  assert.match(view({}), /超出范围/);
  assert.match(view({}), /考点与难度<\/dt><dd[^>]*>通过/);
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
