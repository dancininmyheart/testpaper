// Isolated UI fixture: serves the real frontend and synthetic in-memory API data.
import { createServer } from "vite";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("../../", import.meta.url));
const port = Number(process.env.FRONTEND_FIXTURE_PORT || 5187);
let scenario = "slow";
let revision = 0;
let generation = 0;
let projectStatus = "review_answers";
let generationError = "";
let questions = [];
let batches = [];
let requests = [];
const sessions = new Map();
const failNext = new Set();

function reset(nextScenario) {
  scenario = nextScenario;
  revision += 1;
  generation = 0;
  projectStatus = nextScenario === "questions" ? "review_questions" : "review_answers";
  generationError = "";
  questions = [{ question_id: "q1", question_no: "1", content: "Synthetic original question", reference_answer_status: "generated", reference_answer: { answer_text: "Synthetic old answer" } }];
  batches = Array.from({ length: 20 }, (_, i) => ({
    batch_id: `batch-${String(i).padStart(2, "0")}`, total: 1,
    status: i === 0 ? "running" : i === 1 ? "queued" : i === 2 ? "failed" : "succeeded",
    running: i === 0 ? 1 : 0, queued: i === 1 ? 1 : 0,
    failed: i === 2 ? 1 : 0, succeeded: i > 2 ? 1 : 0, canceled: 0,
    progress: i > 1 ? 1 : 0, students: [], input_mode: "paper_same_page", effective_mode: "paper_same_page",
    template_job_id: null, created_at: "2026-09-14T00:00:00Z", updated_at: "2026-09-14T00:00:00Z",
  }));
  requests = [];
  failNext.clear();
}
reset(scenario);

function json(res, data, status = 200) {
  res.writeHead(status, { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" });
  res.end(JSON.stringify(status >= 400 ? { ok: false, error: { code: "FIXTURE_ERROR", message: data } } : { ok: true, data }));
}

async function readJson(req) {
  const chunks = [];
  for await (const chunk of req) chunks.push(chunk);
  return JSON.parse(Buffer.concat(chunks).toString("utf8") || "{}");
}

const server = await createServer({
  root, configFile: false,
  server: { host: "127.0.0.1", port, strictPort: true },
  esbuild: { jsx: "automatic" },
  plugins: [{
    name: "synthetic-api",
    configureServer(vite) {
      vite.middlewares.use(async (req, res, next) => {
        const url = new URL(req.url, `http://127.0.0.1:${port}`);
        const path = url.pathname;
        if (path === "/__fixture/reset") { reset(url.searchParams.get("scenario") || "slow"); json(res, { scenario }); return; }
        if (path === "/__fixture/state") { json(res, { scenario, projectStatus, generation, requests, batches }); return; }
        if (path === "/__fixture/fail-next") { failNext.add(url.searchParams.get("path")); json(res, {}); return; }
        if (!path.startsWith("/api/v1/")) { next(); return; }
        requests.push({ method: req.method, path, time: Date.now() });
        try {
          if (failNext.delete(path)) { json(res, "Synthetic temporary error", 503); return; }
          if (path === "/api/v1/auth/login") {
            const { username } = await readJson(req);
            const user = { id: username === "A" ? 1 : 2, username, role: "teacher" };
            const token = `synthetic-${username}-${Date.now()}`;
            sessions.set(token, user);
            json(res, { token, user }); return;
          }
          const token = String(req.headers.authorization || "").replace(/^Bearer /, "");
          const user = sessions.get(token);
          if (!user) { json(res, "Synthetic session expired", 401); return; }
          if (path === "/api/v1/auth/me") { json(res, user); return; }
          if (path === "/api/v1/auth/logout") { sessions.delete(token); json(res, {}); return; }
          const project = { project_id: `paper-${user.username.toLowerCase()}`, title: `Synthetic project ${user.username}`, status: projectStatus, error_message: generationError,
            subject: "数学", grade: "初中", created_at: "2026-09-14", question_count: 1, reference_answer_count: 1, student_count: 1 };
          if (path === "/api/v1/paper-projects") { json(res, { items: [project] }); return; }
          if (path === "/api/v1/students") { json(res, { items: [{ id: user.id, student_id: `student-${user.username}`, name: `Synthetic student ${user.username}`, display_name: `Synthetic student ${user.username}` }] }); return; }
          if (path === "/api/v1/analysis/batches") { json(res, { items: batches }); return; }
          const batchMatch = path.match(/^\/api\/v1\/analysis\/batches\/(batch-\d+)(?:\/(.+))?$/);
          if (batchMatch) {
            const batch = batches.find((item) => item.batch_id === batchMatch[1]);
            if (!batch) { json(res, "Unknown batch", 404); return; }
            if (batchMatch[2] === "retry-failed") Object.assign(batch, { status: "queued", failed: 0, canceled: 0, queued: 1, progress: 0 });
            if (batchMatch[2] === "cancel") Object.assign(batch, { status: "canceled", queued: 0, running: 0, canceled: 1, progress: 1 });
            json(res, batch); return;
          }
          const match = path.match(/^\/api\/v1\/paper-projects\/([^/]+)(?:\/(.+))?$/);
          if (match) {
            if (match[1] !== project.project_id) { json(res, "Synthetic other teacher project", 403); return; }
            if (!match[2]) { json(res, project); return; }
            if (["review", "mineru-review"].includes(match[2])) { json(res, { questions, files: {}, source: "database" }); return; }
            if (match[2] === "student-runs") { json(res, { items: [] }); return; }
            if (match[2] === "approve-questions") { questions = (await readJson(req)).questions; projectStatus = "review_answers"; json(res, { status: projectStatus }); return; }
            if (match[2] === "stage/generate-answers") {
              generation += 1;
              const thisGeneration = generation;
              const thisRevision = revision;
              projectStatus = "generating_answers";
              generationError = "";
              const finish = () => {
                if (thisRevision !== revision) return;
                if (scenario === "failure" && thisGeneration === 1) { projectStatus = "error"; generationError = "Synthetic generation failed"; return; }
                projectStatus = "review_answers";
                questions = questions.map((q) => ({ ...q, reference_answer: { answer_text: `Synthetic new answer ${thisGeneration}` } }));
              };
              if (scenario === "fast") finish();
              else setTimeout(finish, 1200);
              json(res, { job_id: `synthetic-generation-${generation}`, status: projectStatus }); return;
            }
            if (match[2] === "stage/approve-answers") { projectStatus = "ready"; json(res, { status: projectStatus }); return; }
            if (match[2] === "report") { json(res, { student_id: `student-${user.username}`, answer_trace: [{ question_id: "1", status: "incorrect", student_answer: `Private answer ${user.username}` }] }); return; }
          }
          json(res, `Unhandled synthetic route: ${path}`, 404);
        } catch (error) { json(res, String(error), 500); }
      });
    },
  }],
});
await server.listen();
console.log(`Synthetic frontend: http://127.0.0.1:${port}/login`);
for (const signal of ["SIGTERM", "SIGINT"]) process.on(signal, async () => { await server.close(); process.exit(0); });
