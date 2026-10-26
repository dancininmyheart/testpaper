import { apiGet } from "./client";

export interface GroupPortraitResponse {
  project_id: string;
  owner_user_id: number;
  subject_key: string | null;
  coverage: CoverageStatistics;
  exam_overview: ExamOverview;
  skill_metrics: SkillMetric[];
  metadata: PortraitMetadata;
  version_token: string;
}

export interface CoverageStatistics {
  submitted_student_count: number;
  reviewed_student_count: number;
  legacy_unfrozen_count: number;
  review_coverage_ratio: number;
}

export interface ExamOverview {
  status: "sufficient_evidence" | "insufficient_evidence" | "no_evidence";
  mean_overall_mastery?: number;
  std_overall_mastery?: number;
}

export interface SkillMetric {
  skill_id: string;
  skill_name: string;
  mean_value: number;
  std_value: number;
  student_count: number;
  total_question_count: number;
  risk_level: "high" | "medium" | "low" | "excellent";
  evidence_strength: number;
}

export interface PortraitMetadata {
  schema_version: string;
  algorithm_version: string;
  generated_at: string;
  source_hash: string;
  revision_cutoff: number;
}

export async function getProjectPortrait(
  projectId: string,
  subjectKey?: string
): Promise<GroupPortraitResponse> {
  const params = subjectKey ? { subject_key: subjectKey } : undefined;
  return apiGet<GroupPortraitResponse>(`/../../api/projects/${projectId}/portrait`, params);
}
