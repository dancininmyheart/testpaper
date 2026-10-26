import { useQuery } from "@tanstack/react-query";
import {
  getProject,
  getProjectReport,
  getProjectReview,
  listProjectStudentRuns,
  listProjects,
  type ProjectData,
  type ProjectStudentRun,
} from "../api/projects";
import { QueryKeys } from "./queryKeys";

export function useProjects() {
  return useQuery({
    queryKey: QueryKeys.projects,
    queryFn: listProjects,
  });
}

export function useProject(projectId: string | undefined) {
  return useQuery({
    queryKey: QueryKeys.project(projectId),
    queryFn: () => getProject(projectId!),
    enabled: !!projectId,
  });
}

export function useProjectReview(projectId: string | undefined) {
  return useQuery({
    queryKey: QueryKeys.review(projectId),
    queryFn: () => getProjectReview(projectId!),
    enabled: !!projectId,
  });
}

export function useProjectStudentRuns(projectId: string | undefined) {
  return useQuery({
    queryKey: QueryKeys.projectStudentRuns(projectId),
    queryFn: () => listProjectStudentRuns(projectId!),
    enabled: !!projectId,
  });
}

export function useProjectReport(projectId: string | undefined) {
  return useQuery({
    queryKey: QueryKeys.projectReport(projectId),
    queryFn: () => getProjectReport(projectId!),
    enabled: !!projectId,
  });
}

export type { ProjectData, ProjectStudentRun };
