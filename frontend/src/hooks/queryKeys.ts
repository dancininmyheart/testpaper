/** Central registry of React Query keys — keeps key shapes consistent across pages and hooks. */

export const QueryKeys = {
  projects: ["projects"] as const,
  project: (id: string | undefined | null) => ["project", id] as const,
  projectStudentRuns: (id: string | undefined | null) =>
    ["project-student-runs", id] as const,
  students: ["students"] as const,
  studentProjects: (studentId: string | undefined | null) =>
    ["student-projects", studentId] as const,
  studentState: (studentId: string | undefined | null) =>
    ["student-state", studentId] as const,
  studentTimeline: (studentId: string | undefined | null) =>
    ["student-timeline", studentId] as const,
  review: (id: string | undefined | null) => ["review", id] as const,
  scores: (id: string | undefined | null, jobId?: string | null) =>
    ["scores", id, jobId || "project"] as const,
  projectReport: (id: string | undefined | null) =>
    ["project-report", id] as const,
  studentProjectReport: (
    studentId: string | undefined | null,
    projectId: string | undefined | null,
  ) => ["student-project-report", studentId, projectId] as const,
  projectFileBlob: (
    projectId: string | undefined | null,
    fileId: number,
  ) => ["project-file-blob", projectId, fileId] as const,
  mineruReview: (id: string | undefined | null) =>
    ["mineru-review", id] as const,
  generatedPaperContent: (id: string | undefined | null) =>
    ["generated-paper-content", id] as const,
};
