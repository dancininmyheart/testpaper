import test from "node:test";
import assert from "node:assert/strict";
import { createTestApp } from "./vite-ssr.mjs";

test("report status labels distinguish wrong, partial and correct answers", async (t) => {
  const app = await createTestApp(t);
  const { normalizeAnalysisReport } = await app.load("/src/components/report/normalizeAnalysisReport.ts");
  const cases = [
    ["correct", "正确"], ["incorrect", "需订正"], ["partially_correct", "部分正确"],
    ["部分正确", "部分正确"], ["不正确", "需订正"], ["wrong", "需订正"],
    ["blank", "未作答"], ["missing", "未作答"], ["not yet corrected", "暂无判断"],
  ];
  const report = normalizeAnalysisReport({ answer_trace: cases.map(([status], index) => ({ question_id: String(index), status })) });
  assert.deepEqual(report.questions.map((question) => question.result), cases.map(([, result]) => result));
});

test("report boolean judgements and score fallback retain their existing precedence", async (t) => {
  const app = await createTestApp(t);
  const { normalizeAnalysisReport } = await app.load("/src/components/report/normalizeAnalysisReport.ts");
  const report = normalizeAnalysisReport({ answer_trace: [
    { question_id: "1", status: "incorrect", is_correct: true, score: 5, max_score: 5 },
    { question_id: "2", status: "correct", is_correct: false, score: 2, max_score: 5 },
    { question_id: "3", status: "unknown", deducted_score: 2, max_score: 5 },
    { question_id: "4", status: "unknown", score: 0, max_score: 5 },
  ] });
  assert.deepEqual(report.questions.map((question) => question.result), ["正确", "部分正确", "部分正确", "需订正"]);
  assert.equal(report.metrics[0].value, "10/20");
});

test("explicit binary grades keep correctness without inventing exam points", async (t) => {
  const app = await createTestApp(t);
  const { normalizeAnalysisReport } = await app.load("/src/components/report/normalizeAnalysisReport.ts");
  const report = normalizeAnalysisReport({ answer_trace: [
    { question_id: "1", grading_status: "graded", correct: true },
    { question_id: "2", grading_status: "graded", correct: false },
    { question_id: "3", grading_status: "graded", score: 2, correct: true },
  ] });
  assert.deepEqual(report.questions.map((q) => q.result), ["正确", "需订正", "暂无判断"]);
  assert.equal(report.metrics[0].value, "暂无数据");
});

test("unobserved and ungradable candidates never contribute to confirmed scores", async (t) => {
  const app = await createTestApp(t);
  const { normalizeAnalysisReport } = await app.load("/src/components/report/normalizeAnalysisReport.ts");
  const report = normalizeAnalysisReport({ answer_trace: [
    { question_id: "1", grading_status: "missing", score: 5, max_score: 5, is_correct: true },
    { question_id: "2", grading_status: "ungradable", score: 0, max_score: 8, is_correct: false },
    { question_id: "3", grading_status: "graded", score: 2, max_score: 5, is_correct: true },
  ] });
  assert.equal(report.metrics[0].value, "2/5");
  assert.deepEqual(report.questions.map((q) => q.result), ["未评分", "无法评分", "部分正确"]);
});

test("pending conflicts preserve provenance while withholding candidate grades", async (t) => {
  const app = await createTestApp(t);
  const { normalizeAnalysisReport } = await app.load("/src/components/report/normalizeAnalysisReport.ts");
  const report = normalizeAnalysisReport({ answer_trace: [{
    question_id: "1", grading_status: "graded", score: 8, max_score: 10, review_required: true,
    reference_source: "generated_fallback", grading_source: "automatic", grading_conflicts: ["参考答案与教师判定冲突"],
  }] });
  assert.equal(report.metrics[0].value, "暂无数据");
  assert.equal(report.questions[0].result, "待审查");
  assert.equal(report.questions[0].referenceSource, "generated_fallback");
  assert.deepEqual(report.questions[0].conflicts, ["参考答案与教师判定冲突"]);
});

test("knowledge estimates retain their kind and evidence units", async (t) => {
  const app = await createTestApp(t);
  const { normalizeAnalysisReport } = await app.load("/src/components/report/normalizeAnalysisReport.ts");
  const report = normalizeAnalysisReport({ student_profile: { mastery: [
    { skill_id: "K1", value: 0.9, value_kind: "profile_estimate", assessment_count: 0, question_count: 0 },
    { skill_id: "K2", value: 0.2, value_kind: "observed_score", assessment_count: 2, question_count: 5 },
  ] } });
  assert.equal(report.mastery[0].valueKind, "profile_estimate");
  assert.equal(report.mastery[1].assessmentCount, 2);
  assert.equal(report.mastery[1].questionCount, 5);
});
