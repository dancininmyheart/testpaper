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
  assert.match(markup, /保留原题的全部主考点和必要次考点/);
  assert.match(markup, /新增一个解题必需的关联次考点/);
  assert.match(markup, /最多增加一步推理/);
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

test("source, passed and unverified questions keep their single numbered math subquestion", async (t) => {
  const app = await createTestApp(t);
  const { default: Detail } = await app.load("/src/pages/QuestionVariantDetail.tsx");
  const source = {
    type: "解答题", stem: "已知 $m=1$，解不等式。", options: [],
    subquestions: ["(1) $\\frac{1}{2}(2x-m)>1$"],
  };
  const question = { ...source, stem: "设 $n=2$，解不等式。", subquestions: ["  (1) $3x-n>1$"] };
  for (const outcome of ["passed", "verification_failed"]) {
    const html = render(Detail, "/question-variants/:jobId", "/question-variants/v", [
      [["question-variant", "v"], {
        job_id: "v", status: "succeeded", outcome, issues: [], result: { source: { question: source }, question },
      }],
    ]);
    assert.match(html, /原题.*已知.*\(1\).*mfrac.*设.*\(1\).*3x-n/s);
    assert.match(html, outcome === "passed" ? /变式题/ : /候选题（未通过验题）/);
    assert.equal(html.match(/[（(]1[)）]/g)?.length, 2);
    assert.equal(html.match(/class="katex"/g)?.length, 4);
  }
});

test("partial verification records still show the question without inventing a math result", async (t) => {
  const app = await createTestApp(t);
  const { default: Detail } = await app.load("/src/pages/QuestionVariantDetail.tsx");
  const question = { type: "解答题", stem: "求解不等式", options: [], subquestions: ["(1) x+1>0"] };
  const html = render(Detail, "/question-variants/:jobId", "/question-variants/v", [
    [["question-variant", "v"], {
      job_id: "v", status: "succeeded", outcome: "passed", issues: [],
      result: { question, verification: { status: "passed" } },
    }],
  ]);
  assert.match(html, /求解不等式.*\(1\).*验题报告/s);
  assert.doesNotMatch(html, /整式校验通过/);
});

test("question body renders stem, options and all subquestions in order", async (t) => {
  const app = await createTestApp(t);
  const { QuestionBody } = await app.load("/src/components/variants/VariantControls.tsx");
  const question = {
    type: "解答题", stem: "选择并说明理由", options: ["A. 正数", "B. 负数"],
    subquestions: ["（1）选出答案", "写出理由"],
  };
  const html = renderToStaticMarkup(h(QuestionBody, { question }));
  assert.equal(html.replace(/<[^>]+>/g, ""), "选择并说明理由A. 正数B. 负数（1）选出答案（2）写出理由");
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

test("planning progress, proposed changes and independent plan checks use the current audit", async (t) => {
  const app = await createTestApp(t);
  const { default: Detail } = await app.load("/src/pages/QuestionVariantDetail.tsx");
  const view = (result, issues = []) => render(Detail, "/question-variants/:jobId", "/question-variants/v", [
    [["question-variant", "v"], {
      job_id: "v", status: result ? "succeeded" : "running", stage: result ? "verify" : "plan",
      outcome: result ? (issues.length ? "verification_failed" : "passed") : null, issues, result,
    }],
  ]);
  assert.match(view(null), /规划关联考点/);
  const main = { topic_id: "A1-4", point_id: "A1-4-3", key_point: "分式的四则运算" };
  const added = { topic_id: "A1-4", point_id: "A1-4-4", key_point: "分式方程" };
  const result = {
    question: { type: "解答题", stem: "化简并求值", options: [], subquestions: [] },
    knowledge: { points: [{ ...main, role: "primary", evidence: "需通分" }] },
    plan: { option: { supports: main, added, insertion: "先求出 $x$", justification: "确定分母" } },
    verification: {
      math_check: { status: "not_applicable", detail: "未覆盖" },
      plan_check: { primary_ok: true, secondary_ok: true, added_ok: true, issues: [] },
      audit: { answers_equivalent: true, solution_valid: true, conditions_complete: true,
        demand_preserved: true, scenario_compliant: true, scenario_changed: null },
    },
  };
  const current = view(result);
  assert.match(current, /A1-4-3.*需通分/s);
  assert.match(current, /命题方案.*A1-4-4.*分式方程.*先求出.*katex.*确定分母/s);
  assert.doesNotMatch(current, /核心解法|重构类型|题面重构|题面新颖性|完成新增步骤后仍区别于原题/);
  for (const label of ["主考点保留", "次考点匹配", "新增考点匹配", "条件或运算结构重构"]) {
    assert.match(current, new RegExp(label + "</dt><dd[^>]*>通过"));
  }
  assert.doesNotMatch(current, /未通过|情境变化<\/dt>/);
  result.verification.audit.scenario_compliant = false;
  result.verification.audit.scenario_changed = true;
  result.verification.plan_check.added_ok = false;
  result.verification.plan_check.issues = ["缺少分式方程"];
  const failed = view(result, ["缺少分式方程"]);
  assert.match(failed, /新增考点匹配<\/dt><dd[^>]*>未通过/);
  assert.match(failed, /条件或运算结构重构<\/dt><dd[^>]*>未通过/);
  assert.equal(failed.match(/缺少分式方程/g).length, 1);
  result.verification.audit.scenario_compliant = null;
  const incomplete = view(result, ["未核实条件变化"]);
  assert.doesNotMatch(incomplete, /情境变化<\/dt>/);
  assert.match(incomplete, /条件或运算结构重构<\/dt><dd[^>]*>未通过/);
});

test("novelty plans render formulas and reject a return to the source after the added step", async (t) => {
  const app = await createTestApp(t);
  const { default: Report } = await app.load("/src/components/variants/VariantReport.tsx");
  const option = {
    supports: { point_id: "A1-4-3", key_point: "分式的四则运算" },
    added: { point_id: "A1-4-4", key_point: "分式方程" },
    core_method: "通分后求 $x+y$", change_type: "条件组合", reconstruction: "改为求 $x-y$",
    insertion: "由分式方程求出未知数", justification: "确定分母",
  };
  const view = (novelty_sufficient, source_recoverable_after_added_step) => {
    const audit = { novelty_sufficient, source_recoverable_after_added_step, scenario_compliant: true };
    const result = { plan: { option }, verification: { audit } };
    return renderToStaticMarkup(h(Report, { job: { status: "succeeded", result } }));
  };
  const passed = view(true, false);
  assert.match(passed, /核心解法 · .*通分后求 .*katex/);
  assert.match(passed, /重构类型 · 条件组合/);
  assert.match(passed, /题面重构 · .*改为求 .*katex/);
  assert.equal(passed.match(/class="katex"/g)?.length, 2);
  const failed = view(false, true);
  for (const label of ["题面新颖性", "完成新增步骤后仍区别于原题"]) {
    assert.match(passed, new RegExp(label + "</dt><dd[^>]*>通过"));
    assert.match(failed, new RegExp(label + "</dt><dd[^>]*>未通过"));
  }
  assert.match(view(false, false), /完成新增步骤后仍区别于原题<\/dt><dd[^>]*>通过/);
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
  assert.match(view({}), /情境变化<\/dt><dd[^>]*>通过/);
  assert.doesNotMatch(view({}), /命题方案|新增考点匹配|条件或运算结构重构/);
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
