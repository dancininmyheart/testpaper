// Real React UI with synthetic, isolated API state. No database, model or user data.
import { createServer } from "vite";
import { fileURLToPath } from "node:url";

const port = Number(process.env.FRONTEND_FIXTURE_PORT || 5188);
const root = fileURLToPath(new URL("../../", import.meta.url));
const user = { id: 99, username: "learning-fixture", role: "teacher" };
const sessions = new Set();
const requests = [];
let referenceVersion = 1;
let resultVersion = 1;
let approvedReferences = false;
let overrides = [];
let stateScenario = "unknown";
const project = () => ({ project_id: "learning", title: "Synthetic learning evidence", status: approvedReferences ? "ready" : "review_answers", subject: "数学", grade: "初中", question_count: 1, student_count: 1 });
const answers = () => [
  { question_id: "Q1", sub_question_id: "a", answer_text: `上传小题答案 v${referenceVersion}`, reference_source: "uploaded", review_status: approvedReferences ? "approved" : "pending", content_hash: `a-${referenceVersion}` },
  { question_id: "Q1", sub_question_id: "b", answer_text: `补全小题答案 v${referenceVersion}`, reference_source: "generated_fallback", review_status: approvedReferences ? "approved" : "conflict", content_hash: `b-${referenceVersion}` },
];
function report() {
  const rows = [
    { question_id: "Q1", sub_question_id: "a", question_text: "第一小题（未评分）", grading_status: "missing", score: 0, max_score: 5, is_correct: false, reference_source: "uploaded" },
    { question_id: "Q1", sub_question_id: "b", question_text: "第二小题（无法评分）", grading_status: "ungradable", score: 5, max_score: 5, is_correct: true, reference_source: "generated_fallback" },
    { question_id: "Q2", question_text: "存在评分冲突", grading_status: "graded", score: 5, max_score: 5, review_required: true, grading_conflicts: ["参考答案与教师结论冲突"], reference_source: "generated" },
    { question_id: "Q3", question_text: "已审核的部分得分", grading_status: "graded", score: 2, max_score: 5, is_correct: true, grading_source: "teacher", reference_source: "uploaded" },
  ].map((row) => {
    const edit = overrides.find((item) => item.question_id === row.question_id && (item.sub_question_id || "") === (row.sub_question_id || ""));
    return edit ? { ...row, ...edit, grading_status: "graded", review_required: false, grading_conflicts: [], grading_source: "teacher", is_correct: edit.score === edit.max_score } : row;
  });
  return { result_hash: `result-${resultVersion}`, student_id: "S1", answer_trace: rows,
    student_profile: { mastery: [{ skill_id: "K-profile", name: "模型画像估计", value: 0.95, value_kind: "profile_estimate", question_count: 0, assessment_count: 0 }] } };
}
function learningState() {
  const legacy = stateScenario === "v2";
  const measured = stateScenario === "measured";
  const summary = { overall_mastery: legacy ? 0.7 : measured ? 0 : null, overall_literacy: null, risk_level: "unknown", exam_count: measured ? 2 : 1, weak_skill_count: measured ? 1 : 0, strong_skill_count: 0, recommendations: [], comparison_status: measured ? "not_comparable" : "insufficient_evidence" };
  const profile = { skill_id: "K-profile", name: "模型画像估计", value: 0.95, value_kind: "profile_estimate", question_count: 0, assessment_count: 0, confidence: null, uncertainty: null };
  const observed = { skill_id: "K-observed", name: "实测零分知识点", value: 0, value_kind: "observed_score", question_count: 4, assessment_count: 2, confidence: null, uncertainty: null };
  const state = { student_id: "S1", source_version: legacy ? "student_state_v2" : "student_state_v3", summary, mastery: measured ? [observed, profile] : [profile], literacy: [], evidence: stateScenario === "paused" ? { model_status: "paused", pause_reason: "model_rollback_requires_replay" } : {}, source_report_ids: ["r1"], updated_at: "2026-09-14" };
  const point = { report_id: "r1", project_id: "learning", title: "Synthetic single exam", summary, reviewed_at: "2026-09-14", observed_at: measured ? "2026-09-10" : null, time_source: measured ? "assessment_time" : "unknown",
    delta: { overall_mastery: measured ? 0.4 : null, overall_literacy: null, weak_skill_count: 0, strong_skill_count: 0, comparison_status: summary.comparison_status },
    weak_skills: measured ? [observed] : [], strong_skills: [], improved_skills: [], new_weak_skills: [], literacy: [], evidence: {} };
  return { state, timeline: { student_id: "S1", source_version: state.source_version, items: [point], next_cursor: null } };
}
function send(res, data, status = 200) {
  res.writeHead(status, { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" });
  res.end(JSON.stringify(status < 400 ? { ok: true, data } : { ok: false, error: { code: "FIXTURE_CONFLICT", message: data } }));
}
async function body(req) { const chunks = []; for await (const chunk of req) chunks.push(chunk); return JSON.parse(Buffer.concat(chunks).toString("utf8") || "{}"); }
const server = await createServer({ root, configFile: false, esbuild: { jsx: "automatic" }, server: { host: "127.0.0.1", port, strictPort: true },
  plugins: [{ name: "learning-fixture", configureServer(vite) { vite.middlewares.use(async (req, res, next) => {
    const url = new URL(req.url, `http://127.0.0.1:${port}`); const path = url.pathname;
    if (path === "/__fixture/state") { send(res, { referenceVersion, resultVersion, approvedReferences, overrides, requests, stateScenario }); return; }
    if (path === "/__fixture/change-reference") { referenceVersion++; approvedReferences = false; send(res, {}); return; }
    if (path === "/__fixture/change-result") { resultVersion++; send(res, {}); return; }
    if (path === "/__fixture/student") { stateScenario = url.searchParams.get("scenario") || "unknown"; send(res, {}); return; }
    if (!path.startsWith("/api/v1/")) { next(); return; }
    try {
      const payload = req.method === "POST" ? await body(req) : undefined;
      requests.push({ method: req.method, path, body: path.includes("auth/") ? undefined : payload });
      if (path === "/api/v1/auth/login") { const token = `fixture-${Date.now()}`; sessions.add(token); send(res, { token, user }); return; }
      const token = String(req.headers.authorization || "").replace(/^Bearer /, "");
      if (!sessions.has(token)) { send(res, "测试会话已失效", 401); return; }
      if (path.endsWith("/auth/me")) { send(res, user); return; }
      if (path.endsWith("/auth/logout")) { sessions.delete(token); send(res, {}); return; }
      if (path === "/api/v1/paper-projects") { send(res, { items: [project()] }); return; }
      if (path === "/api/v1/students") { send(res, { items: [{ id: 1, student_id: "S1", name: "Synthetic student", grade: "初中" }] }); return; }
      if (path === "/api/v1/analysis/batches") { send(res, { items: [] }); return; }
      if (path === "/api/v1/paper-projects/learning") { send(res, project()); return; }
      if (path.endsWith("/learning/review")) { send(res, { reference_manifest_hash: `manifest-${referenceVersion}`, reference_answers: answers(), questions: [{ question_id: "Q1", question_no: "1", content: "Synthetic shared question", sub_questions: [{ sub_question_id: "a", content: "第一小题" }, { sub_question_id: "b", content: "第二小题" }] }] }); return; }
      if (path.endsWith("/stage/approve-answers")) {
        if (payload.expected_manifest_hash !== `manifest-${referenceVersion}`) { send(res, "参考答案版本已变化，请核对新答案后重新确认。", 409); return; }
        approvedReferences = true; send(res, { status: "ready" }); return;
      }
      if (path.endsWith("/score-review")) { send(res, report()); return; }
      if (path.endsWith("/approve-scores")) {
        if (payload.score_overrides?.length && payload.expected_result_hash !== `result-${resultVersion}`) { send(res, "评分版本已变化，请重新载入后再改分。", 409); return; }
        overrides.push(...(payload.score_overrides || [])); resultVersion++; send(res, { student_id: "S1", status: "approved" }); return;
      }
      if (path.endsWith("/student-runs") || path.endsWith("/S1/projects")) { send(res, { items: [] }); return; }
      if (path.endsWith("/S1/state") || path.endsWith("/S1/state:rebuild")) { send(res, learningState().state); return; }
      if (path.endsWith("/S1/timeline")) { send(res, learningState().timeline); return; }
      if (path.endsWith("/S1/projects/learning/report")) { send(res, report()); return; }
      send(res, `Unhandled fixture route ${path}`, 404);
    } catch (error) { send(res, String(error), 500); }
  }); } }],
});
await server.listen(); console.log(`Learning fixture: http://127.0.0.1:${port}/login`);
for (const signal of ["SIGTERM", "SIGINT"]) process.on(signal, async () => { await server.close(); process.exit(0); });
