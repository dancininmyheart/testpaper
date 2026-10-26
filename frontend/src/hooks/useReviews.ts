import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  approveQuestions,
  approveRecognition,
  approveReferenceAnswers,
  approveScores,
  approveStudentRunScores,
  generateReferenceAnswers,
  getMineruReview,
  getProjectReview,
  getScoreReview,
  triggerExtraction,
  uploadAnswerKeyFiles,
} from "../api/projects";
import { QueryKeys } from "./queryKeys";

export function useTriggerExtraction(projectId: string | undefined) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => triggerExtraction(projectId!),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: QueryKeys.project(projectId) });
    },
  });
}

export function useApproveQuestions(projectId: string | undefined) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (questions?: unknown[]) =>
      approveQuestions(projectId!, questions),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: QueryKeys.project(projectId) });
      queryClient.invalidateQueries({ queryKey: QueryKeys.review(projectId) });
    },
  });
}

export function useProjectReview(projectId: string | undefined) {
  return useQuery({
    queryKey: QueryKeys.review(projectId),
    queryFn: () => getProjectReview(projectId!),
    enabled: !!projectId,
  });
}

export function useMineruReview(projectId: string | undefined) {
  return useQuery({
    queryKey: QueryKeys.mineruReview(projectId),
    queryFn: () => getMineruReview(projectId!),
    enabled: !!projectId,
  });
}

export function useGenerateReferenceAnswers(projectId: string | undefined) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => generateReferenceAnswers(projectId!),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: QueryKeys.project(projectId) });
    },
  });
}

export function useUploadAnswerKeyFiles(projectId: string | undefined) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (files: File[]) => uploadAnswerKeyFiles(projectId!, files),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: QueryKeys.project(projectId) });
    },
  });
}

export function useApproveReferenceAnswers(projectId: string | undefined) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => approveReferenceAnswers(projectId!),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: QueryKeys.project(projectId) });
    },
  });
}

export function useApproveRecognition(projectId: string | undefined) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => approveRecognition(projectId!),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: QueryKeys.project(projectId) });
    },
  });
}

export function useScoreReview(
  projectId: string | undefined,
  jobId?: string | null,
) {
  return useQuery({
    queryKey: QueryKeys.scores(projectId, jobId),
    queryFn: () => getScoreReview(projectId!),
    enabled: !!projectId,
  });
}

export function useApproveScores(
  projectId: string | undefined,
  jobId?: string | null,
  studentId?: string | null,
) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => {
      if (jobId) {
        return approveStudentRunScores(projectId!, jobId);
      }
      return approveScores(projectId!);
    },
    onSuccess: () => {
      queryClient.invalidateQueries({
        queryKey: QueryKeys.scores(projectId, jobId),
      });
      queryClient.invalidateQueries({
        queryKey: QueryKeys.projectStudentRuns(projectId),
      });
      if (studentId) {
        queryClient.invalidateQueries({
          queryKey: QueryKeys.studentState(studentId),
        });
        queryClient.invalidateQueries({
          queryKey: QueryKeys.studentProjects(studentId),
        });
      }
    },
  });
}
