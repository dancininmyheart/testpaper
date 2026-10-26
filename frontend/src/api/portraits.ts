/**
 * Group Portrait API Client
 *
 * Provides typed API calls for group portrait endpoints.
 */

import { apiClient } from './client';

export interface SkillMetric {
  skill_id: string;
  skill_name: string;
  mean_value: number;
  student_count: number;
  question_count: number;
  evidence_strength: 'weak' | 'moderate' | 'strong';
}

export interface GroupPortraitResponse {
  version_token: string;
  subject_key: string | null;
  skill_metrics: SkillMetric[];
  coverage: {
    total_students: number;
    reviewed_students: number;
    coverage_rate: number;
  };
}

export interface GroupPortraitErrorResponse {
  error: string;
  details?: string;
}

/**
 * Fetch group portrait for a project
 */
export async function getProjectPortrait(
  projectId: number,
  subjectKey?: string
): Promise<GroupPortraitResponse> {
  const params = new URLSearchParams();
  if (subjectKey) {
    params.append('subject_key', subjectKey);
  }

  const url = `/api/projects/${projectId}/portrait${params.toString() ? '?' + params.toString() : ''}`;
  const response = await apiClient.get<GroupPortraitResponse>(url);
  return response.data;
}

// ============================================================================
// Evidence Detail API
// ============================================================================

export interface ScoringManifest {
  manifest_hash: string;
  scale_policy: string;
  question_count: number;
  total_max_score: number;
}

export interface LearningContext {
  student_pk: number;
  subject_key: string;
  skill_namespace: string;
  scoring_manifest: ScoringManifest;
  observed_at?: string;
  observed_at_precision?: string;
}

export interface EvidenceRow {
  question_id: string;
  student_score: number;
  max_score: number;
  skills: string[];
  [key: string]: any;
}

export interface EvidenceDetailResponse {
  revision_id: number;
  student_pk: number;
  student_id: string;
  project_id: string;
  owner_user_id: number;
  learning_context: LearningContext | null;
  context_hash: string | null;
  evidence_rows: EvidenceRow[];
  reviewed_at: string;
  observed_at: string;
  time_source: string;
}

/**
 * Fetch evidence detail for a specific revision
 */
export async function getEvidenceDetail(
  revisionId: number
): Promise<EvidenceDetailResponse> {
  const url = `/api/portraits/evidence/${revisionId}`;
  const response = await apiClient.get<EvidenceDetailResponse>(url);
  return response.data;
}

// ============================================================================
// Project Students API
// ============================================================================

export interface ProjectStudent {
  revision_id: number;
  student_pk: number;
  student_id: string;
  total_score: number;
  max_score: number;
  score_rate: number;
  reviewed_at: string;
  context_hash: string | null;
}

export interface ProjectStudentsResponse {
  project_id: string;
  students: ProjectStudent[];
  total_count: number;
}

/**
 * Fetch student list with revision IDs for a project
 */
export async function getProjectStudents(
  projectId: number
): Promise<ProjectStudentsResponse> {
  const url = `/api/projects/${projectId}/students`;
  const response = await apiClient.get<ProjectStudentsResponse>(url);
  return response.data;
}
