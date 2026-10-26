import test from "node:test";
import assert from "node:assert/strict";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Routes, Route } from "react-router-dom";
import { StaticRouter } from "react-router-dom/server.js";
import { createTestApp } from "./vite-ssr.mjs";

async function renderStudent(t, state, items = []) {
  const app = await createTestApp(t);
  const { default: StudentDetail } = await app.load("/src/pages/StudentDetailPage.tsx");
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  t.after(() => client.clear());
  client.setQueryData(["student-projects", "S1"], []);
  client.setQueryData(["student-state", "S1"], state);
  client.setQueryData(["student-timeline", "S1"], { source_version: state.source_version, items });
  return renderToStaticMarkup(React.createElement(QueryClientProvider, { client },
    React.createElement(StaticRouter, { location: "/students/S1" },
      React.createElement(Routes, null,
        React.createElement(Route, { path: "/students/:studentId", element: React.createElement(StudentDetail) })))));
}
const summary = { overall_mastery: null, overall_literacy: null, risk_level: "unknown", exam_count: 1, weak_skill_count: 0, strong_skill_count: 0, comparison_status: "insufficient_evidence" };
const point = { report_id: "r1", project_id: "p1", title: "Synthetic exam", reviewed_at: "2026-09-14", observed_at: null, time_source: "unknown", summary,
  delta: { overall_mastery: null, overall_literacy: null, weak_skill_count: 0, strong_skill_count: 0, comparison_status: "insufficient_evidence" },
  weak_skills: [], strong_skills: [], improved_skills: [], new_weak_skills: [], literacy: [], evidence: {} };

test("v3 unknown evidence stays unknown and profile estimates do not become strong skills", async (t) => {
  const html = await renderStudent(t, { source_version: "student_state_v3", summary, mastery: [
    { skill_id: "K1", name: "Synthetic profile", value: 0.95, value_kind: "profile_estimate", question_count: 0, assessment_count: 0, confidence: null, uncertainty: null },
  ], literacy: [] }, [point]);
  assert.ok(html.includes("画像估计"));
  assert.ok(html.includes("证据不足"));
  assert.ok(html.includes("发生时间未知"));
  assert.doesNotMatch(html, />0%<|height:10%|>95%<.*优势知识点/s);
  assert.doesNotMatch(html, /掌握度变化[^]*>0%</);
});

test("v3 observed zero remains measurable while a coverage change is not shown as progress", async (t) => {
  const measured = { ...summary, overall_mastery: 0, exam_count: 2, comparison_status: "not_comparable" };
  const html = await renderStudent(t, { source_version: "student_state_v3", summary: measured, mastery: [
    { skill_id: "K2", name: "Synthetic measured", value: 0, value_kind: "observed_score", question_count: 4, assessment_count: 2, confidence: null, uncertainty: null },
  ], literacy: [] }, [{ ...point, summary: measured, delta: { ...point.delta, overall_mastery: 0.4, comparison_status: "not_comparable" } }]);
  assert.ok(html.includes("审核得分指数"));
  assert.ok(html.includes("2 次考试") && html.includes("4 题"));
  assert.ok(html.includes("不可比较"));
  assert.doesNotMatch(html, /\+40%/);
  assert.ok(html.includes(">0%<"));
});

test("v2 snapshots still render known numbers without invented confidence", async (t) => {
  const html = await renderStudent(t, { source_version: "student_state_v2", summary: { ...summary, overall_mastery: 0.7 }, mastery: [], literacy: [] });
  assert.ok(html.includes("70%"));
  assert.doesNotMatch(html, /100%.*置信|置信.*100%/);
});

test("v3 assessment time and literacy estimates keep their source labels", async (t) => {
  const html = await renderStudent(t, { source_version: "student_state_v3", summary, mastery: [], literacy: [
    { literacy_id: "L1", name: "素养估计", value: 0.8, value_kind: "profile_estimate", question_count: 0, assessment_count: 0, uncertainty: null },
  ] }, [{ ...point, observed_at: "2026-09-10", time_source: "assessment" }]);
  assert.ok(html.includes("考试时间 2026-09-10"));
  assert.ok(html.includes("画像估计") && html.includes("不确定性未校准"));
});

test("a paused v3 snapshot never appears to include newer approved evidence", async (t) => {
  const html = await renderStudent(t, { source_version: "student_state_v3", summary: { ...summary, overall_mastery: 0.7 }, mastery: [], literacy: [],
    evidence: { model_status: "paused", pause_reason: "model_rollback_requires_replay" } });
  assert.match(html, /学情更新已暂停，当前显示最近核验快照/);
  assert.match(html, /70%/);
});
