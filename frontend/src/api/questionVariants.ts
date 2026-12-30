import { apiGet, apiGetBlob, apiPost, apiPostForm } from "./client";

export const questionTypes = ["单选题", "多选题", "填空题", "解答题", "判断题", "简答题"];
export const canStartVariant = (status: string) => ["review_answers", "ready", "completed", "paper_ready"].includes(status);
export interface VariantQuestion {
  type: string;
  stem: string;
  options: string[];
  subquestions: string[];
}
export interface VariantSolution {
  steps: string[];
  answers: string[];
  selected_options: string[];
}
interface PointRef {
  topic_id: string;
  point_id: string;
  key_point: string;
}
export interface KnowledgeProfile {
  points: { topic_id: string; point_id?: string | null; key_point: string; role: string; evidence: string }[];
  difficulty_basis: string;
}
export interface GenerationPlan {
  primary: PointRef[];
  secondary: PointRef[];
  core_relations: string[];
  target_type: string;
  allowed_change: string;
  option: {
    added: PointRef;
    supports: PointRef;
    core_method?: string;
    change_type?: "条件组合" | "运算结构" | "间接提取";
    reconstruction?: string;
    insertion: string;
    justification: string;
    added_steps: number;
    reading_increase: boolean;
  };
}

export interface VariantJob {
  job_id: string;
  source_kind: "project" | "image";
  project_id?: string | null;
  question_id?: string | null;
  parent_job_id?: string | null;
  created_at: string;
  status: "queued" | "running" | "succeeded" | "failed" | "canceled";
  outcome: "passed" | "needs_review" | "verification_failed" | "error" | null;
  stage: string;
  attempts: number;
  issues: string[];
  can_export: boolean;
  can_retry: boolean;
}

export interface VariantDetail extends VariantJob {
  image_url?: string;
  project_figure_urls?: string[];
  can_revise: boolean;
  result: {
    warnings?: string[];
    figure_check?: {
      status: "text_sufficient" | "supplemented" | "needs_review";
      conditions: string[];
      issues: string[];
    } | null;
    attempt_summaries?: {attempt: number; status: string; issues: string[]}[];
    source: { question: VariantQuestion | null; question_count: number; requires_unreadable_figure: boolean } | null;
    question: VariantQuestion | null;
    reference_solution: VariantSolution | null;
    knowledge: KnowledgeProfile | null;
    plan?: GenerationPlan | null;
    candidate_attempt: number | null;
    generated_question: { scenario_difference: string } | null;
    verification: {
      status: "passed" | "failed" | "needs_review";
      independent: { solution: VariantSolution | null };
      knowledge: KnowledgeProfile | null;
      math_check?: { status: "verified" | "not_applicable" | "error"; detail: string } | null;
      plan_check?: { primary_ok: boolean; secondary_ok: boolean; added_ok: boolean; issues: string[] } | null;
      audit: {
        novelty_sufficient?: boolean;
        source_recoverable_after_added_step?: boolean;
        answers_equivalent: boolean;
        solution_valid: boolean;
        conditions_complete: boolean;
        demand_preserved: boolean;
        scenario_compliant?: boolean | null;
        scenario_changed?: boolean | null;
      } | null;
    } | null;
  } | null;
}

export type Submission = Pick<VariantJob, "job_id" | "status">;
const base = "/question-variants";
const path = (id: string) => base + "/" + encodeURIComponent(id);

export function submitProjectVariant(projectId: string, source: Record<string, unknown>, type: string, requestId: string) {
  return apiPost<Submission>("/paper-projects/" + encodeURIComponent(projectId) + base, {
    question_id: source.question_id, expected_source_hash: source.source_hash,
    question_type: type || undefined, request_id: requestId,
  });
}

export function submitImageVariant(image: File, requestId: string) {
  const form = new FormData();
  form.set("image", image);
  form.set("request_id", requestId);
  return apiPostForm<Submission>(base, form);
}

export function retryVariant(jobId: string, requestId: string, question?: VariantQuestion) {
  return apiPost<Submission>(path(jobId) + "/retry", { request_id: requestId, question });
}

export function listVariants(offset: number, limit: number) {
  return apiGet<{ items: VariantJob[] }>(base, { offset, limit });
}
export const getVariant = (id: string) => apiGet<VariantDetail>(path(id));
export const getVariantImage = (id: string) => apiGetBlob(path(id) + "/image");
export const getVariantFigure = (id: string, index: number) => apiGetBlob(path(id) + "/figures/" + index);
export const exportVariant = (id: string, format: "json" | "md") =>
  apiGetBlob(path(id) + "/export?format=" + format);
