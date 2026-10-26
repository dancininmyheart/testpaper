import test from "node:test";
import assert from "node:assert/strict";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Routes, Route } from "react-router-dom";
import { StaticRouter } from "react-router-dom/server.js";
import { createTestApp, apiResponse } from "./vite-ssr.mjs";

test("report rendering distinguishes missing, conflict, teacher judgement and estimates", async (t) => {
  const app = await createTestApp(t);
  const { default: ReportView } = await app.load("/src/components/report/ReportView.tsx");
  const html = renderToStaticMarkup(React.createElement(ReportView, { mode: "review", report: {
    answer_trace: [
      { question_id: "1", grading_status: "missing", is_correct: false, score: 0, max_score: 5 },
      { question_id: "2", grading_status: "ungradable", is_correct: true, score: 5, max_score: 5 },
      { question_id: "3", grading_status: "graded", review_required: true, grading_conflicts: ["参考答案与人工结论冲突"], reference_source: "generated_fallback" },
      { question_id: "4", grading_status: "graded", score: 2, max_score: 5, grading_source: "teacher" },
    ],
    student_profile: { mastery: [
      { skill_id: "K1", value: 0.9, value_kind: "profile_estimate" },
      { skill_id: "K2", value: 0.2, value_kind: "observed_score", assessment_count: 2, question_count: 5 },
    ] },
  } }));
  for (const label of ["未评分", "无法评分", "待审查", "参考答案与人工结论冲突", "生成补全", "人工裁决", "画像估计", "审核得分指数"]) {
    assert.ok(html.includes(label), `Expected visible evidence label: ${label}`);
  }
  assert.doesNotMatch(html, />\s*错误\s*</);
});

test("score review explains that archiving will not turn pending candidates into learning evidence", async (t) => {
  const app = await createTestApp(t);
  const { default: ScoreReview } = await app.load("/src/pages/ScoreReview.tsx");
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  t.after(() => client.clear());
  client.setQueryData(["scores", "p", "j"], { result_hash: "result-v1", answer_trace: [{ question_id: "1", grading_status: "missing", score: 0, max_score: 5 }] });
  client.setQueryData(["project", "p"], { status: "ready" });
  const html = renderToStaticMarkup(React.createElement(QueryClientProvider, { client },
    React.createElement(StaticRouter, { location: "/projects/p/scoring/j" },
      React.createElement(Routes, null,
        React.createElement(Route, { path: "/projects/:id/scoring/:jobId", element: React.createElement(ScoreReview) })))));
  assert.ok(html.includes("未评分或待审候选不会计入学情"));
  assert.ok(html.includes("人工改分"));
  assert.ok(html.includes('type="number"'));
});

test("manual score approval carries result version and exact sibling identity", async (t) => {
  const app = await createTestApp(t);
  const { apiClient } = await app.load("/src/api/client.ts");
  const { approveStudentRunScores } = await app.load("/src/api/projects.ts");
  const payload = { expected_result_hash: "displayed-v1", score_overrides: [{ question_id: "Q1", sub_question_id: "b", score: 2, max_score: 5 }] };
  let sent;
  apiClient.defaults.adapter = async (config) => { sent = config.data ? JSON.parse(config.data) : null; return apiResponse(config, { status: "approved" }); };
  await approveStudentRunScores("p", "j", payload);
  assert.deepEqual(sent, payload);
});

test("literacy estimates and missing values are explicit in the shared report", async (t) => {
  const app = await createTestApp(t);
  const { default: ReportView } = await app.load("/src/components/report/ReportView.tsx");
  const html = renderToStaticMarkup(React.createElement(ReportView, { report: { student_profile: { literacy: [
    { literacy_id: "L1", name: "估计维度", value: null, value_kind: "profile_estimate", confidence: null },
  ] } } }));
  assert.match(html, /画像估计/);
  assert.match(html, /不确定性未校准/);
  assert.doesNotMatch(html, /width:0%/);
});

test("answer uploads preserve optional assessment time and legacy model options", async (t) => {
  const app = await createTestApp(t);
  const { apiClient } = await app.load("/src/api/client.ts");
  const { analyzeAnswerSheet } = await app.load("/src/api/projects.ts");
  const forms = [];
  apiClient.defaults.adapter = async (config) => { forms.push(config.data); return apiResponse(config, { job_id: "j" }); };
  const file = new File(["synthetic answer"], "answer.txt");
  await analyzeAnswerSheet("p", "S1", [file], { visionProfile: "vision", textProfile: "text", assessmentTime: "2026-09-14T09:00:00+08:00" });
  await analyzeAnswerSheet("p", "S1", [file], { textProfile: "legacy-text" });
  assert.equal(forms[0].get("assessment_time"), "2026-09-14T09:00:00+08:00");
  assert.equal(forms[0].get("vision_profile"), "vision");
  assert.equal(forms[0].get("text_profile"), "text");
  assert.equal(forms[0].get("student_id"), "S1");
  assert.equal(forms[0].get("answer_sheet_files").name, "answer.txt");
  assert.equal(forms[1].get("assessment_time"), null);
  assert.equal(forms[1].get("text_profile"), "legacy-text");
});
