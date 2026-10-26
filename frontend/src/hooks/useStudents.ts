import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  createStudent,
  getStudentState,
  getStudentTimeline,
  listStudentProjects,
  listStudents,
  rebuildStudentState,
  type StudentData,
  type StudentProjectHistory,
  type StudentStateSnapshot,
  type StudentTimelineResponse,
} from "../api/students";
import { QueryKeys } from "./queryKeys";

export function useStudents() {
  return useQuery({
    queryKey: QueryKeys.students,
    queryFn: listStudents,
  });
}

export function useStudentProjects(studentId: string | undefined) {
  return useQuery({
    queryKey: QueryKeys.studentProjects(studentId),
    queryFn: () => listStudentProjects(studentId!),
    enabled: !!studentId,
  });
}

export function useStudentState(studentId: string | undefined) {
  return useQuery({
    queryKey: QueryKeys.studentState(studentId),
    queryFn: () => getStudentState(studentId!),
    enabled: !!studentId,
  });
}

export function useStudentTimeline(
  studentId: string | undefined,
  limit = 12,
) {
  return useQuery({
    queryKey: QueryKeys.studentTimeline(studentId),
    queryFn: () => getStudentTimeline(studentId!, limit),
    enabled: !!studentId,
  });
}

export function useRebuildStudentState() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (studentId: string) => rebuildStudentState(studentId),
    onSuccess: (_data, studentId) => {
      queryClient.invalidateQueries({
        queryKey: QueryKeys.studentState(studentId),
      });
      queryClient.invalidateQueries({
        queryKey: QueryKeys.studentTimeline(studentId),
      });
    },
  });
}

export function useCreateStudent() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: { student_id: string; name: string; grade: string }) =>
      createStudent(input),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: QueryKeys.students });
    },
  });
}

export type {
  StudentData,
  StudentProjectHistory,
  StudentStateSnapshot,
  StudentTimelineResponse,
};
