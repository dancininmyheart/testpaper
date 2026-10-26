import { useEffect, useState } from "react";
import { useParams, Link } from "react-router-dom";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import {
  getProject,
  getScoreReview,
  getStudentRunScoreReview,
  approveRecognition,
  approveScores,
  approveStudentRunScores,
  type ScoreApproval,
} from "../api/projects";
import Button from "../components/ui/Button";
import ReportView from "../components/report/ReportView";
import { normalizeAnalysisReport } from "../components/report/normalizeAnalysisReport";
import { AlertCircle, ArrowLeft, CheckCircle2, ClipboardCheck, Loader2 } from "lucide-react";

export default function ScoreReview() {
  const { id, jobId } = useParams<{ id: string; jobId?: string }>();
  const queryClient = useQueryClient();
  const [actionMessage, setActionMessage] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [scoreEdits, setScoreEdits] = useState<Record<string, { question_id: string; sub_question_id: string; score: string; max_score: string }>>({});
  const [editingHash, setEditingHash] = useState<string>();
  useEffect(() => { setScoreEdits({}); setEditingHash(undefined); }, [id, jobId]);

  const { data: scoreData, isLoading } = useQuery({
    queryKey: ["scores", id, jobId || "project"],
    queryFn: () => jobId ? getStudentRunScoreReview(id!, jobId) : getScoreReview(id!),
    enabled: !!id,
  });

  const { data: project } = useQuery({
    queryKey: ["project", id],
    queryFn: () => getProject(id!),
    enabled: !!id,
  });

  const isRecognitionReview = project?.status === "review_recognition";
  const canApprove = !!jobId || project?.status === "review_recognition" || project?.status === "review_scores";
  const reviewQuestions = normalizeAnalysisReport(scoreData).questions;
  const hasUnconfirmedEvidence = reviewQuestions.some((item) =>
    item.reviewRequired || ["missing", "ungradable"].includes(item.gradingStatus)
  );
  const approveLabel = isRecognitionReview ? "确认识别结果并发布" : "确认评分并发布";
  const unavailableReason = !jobId && project && !canApprove
    ? `当前项目状态为 ${project.status}，不能执行项目级评分发布。请从项目工作台的学生批改运行记录进入单个学生作答明细，或等待项目进入待审查评分状态。`
    : "";
  const approveMut = useMutation({
    mutationFn: () => {
      const edits = Object.values(scoreEdits);
      let approval: ScoreApproval | undefined;
      if (edits.length) {
        if (!editingHash) throw new Error("缺少评分版本，请刷新报告后再改分。");
        const overrides = edits.map((edit) => {
          const score = Number(edit.score), maxScore = Number(edit.max_score);
          if (!edit.score.trim() || !edit.max_score.trim() || !Number.isFinite(score) || !Number.isFinite(maxScore) || maxScore <= 0 || score < 0 || score > maxScore) {
            throw new Error("请填写有效得分与满分：满分须大于 0，得分应在 0 到满分之间。");
          }
          return { question_id: edit.question_id, sub_question_id: edit.sub_question_id, score, max_score: maxScore };
        });
        approval = { expected_result_hash: editingHash, score_overrides: overrides };
      }
      return jobId ? approveStudentRunScores(id!, jobId, approval)
        : isRecognitionReview ? approveRecognition(id!) : approveScores(id!, approval);
    },
    onMutate: () => {
      setActionMessage(null);
      setActionError(null);
    },
    onSuccess: (data) => {
      setScoreEdits({}); setEditingHash(undefined);
      const studentId = typeof (data as any)?.student_id === "string" ? (data as any).student_id : "";
      queryClient.invalidateQueries({ queryKey: ["project", id] });
      queryClient.invalidateQueries({ queryKey: ["scores", id, jobId || "project"] });
      queryClient.invalidateQueries({ queryKey: ["project-student-runs", id] });
      if (studentId) {
        queryClient.invalidateQueries({ queryKey: ["student-state", studentId] });
        queryClient.invalidateQueries({ queryKey: ["student-projects", studentId] });
        queryClient.invalidateQueries({ queryKey: ["student-timeline", studentId] });
        queryClient.invalidateQueries({ queryKey: ["student-project-report", studentId] });
      }
      setActionMessage(
        jobId
          ? "评分已发布，审核证据已保存。"
          : isRecognitionReview
            ? "识别结果已确认，项目已进入评分审查。"
            : "评分已发布，项目报告已生成。"
      );
    },
    onError: (err: any) => {
      setActionError(err?.message || "发布失败，请检查项目状态或后端服务。");
    },
  });

  if (isLoading) {
    return (
      <div className="flex flex-col items-center justify-center py-32 space-y-4">
        <Loader2 className="w-8 h-8 animate-spin text-primary" />
        <div className="text-sm text-[var(--color-text-muted)] font-medium">评分审查数据载入中...</div>
      </div>
    );
  }

  return (
    <div className="max-w-5xl mx-auto px-4 py-6 space-y-6">
      <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-4">
        <div>
          <Link to={`/projects/${id}`} className="inline-flex h-9 items-center gap-2 rounded-lg border border-slate-200 bg-white px-3 text-sm font-semibold text-slate-700 shadow-sm transition-colors hover:border-primary/30 hover:bg-primary/5 hover:text-primary mb-3">
            <ArrowLeft className="w-4 h-4" /> 返回项目
          </Link>
          <div className="flex items-center gap-2.5">
            <div className="w-9 h-9 rounded-xl bg-primary/10 flex items-center justify-center text-primary">
              <ClipboardCheck className="w-5 h-5" />
            </div>
            <div>
              <h1 className="text-xl font-bold text-slate-800 tracking-tight">作答审查</h1>
              <p className="text-xs text-[var(--color-text-muted)] mt-0.5">请仔细核对识别与对错判定结果，确认无误后提交</p>
            </div>
          </div>
        </div>

        <div className="flex items-center gap-3">
          {scoreData && (
            <Button
              variant="primary"
              onClick={() => approveMut.mutate()}
              disabled={approveMut.isPending || !canApprove}
              className="shadow-premium px-6 py-2.5 flex items-center gap-2"
            >
              {approveMut.isPending ? (
                <>
                  <Loader2 className="w-4 h-4 animate-spin" />
                  <span>提交确认中...</span>
                </>
              ) : (
                <>
                  <CheckCircle2 className="w-4 h-4" />
                  <span>{approveLabel}</span>
                </>
              )}
            </Button>
          )}
        </div>
      </div>

      {unavailableReason && (
        <div className="flex items-start gap-2.5 rounded-2xl border border-amber-100 bg-amber-50 px-4 py-3 text-xs font-medium text-amber-700">
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
          <span>{unavailableReason}</span>
        </div>
      )}
      {hasUnconfirmedEvidence && (
        <p role="note" className="rounded-xl border border-amber-200 bg-amber-50 p-4 text-xs text-amber-800">
          未评分或待审候选不会计入学情。确认归档仅保留现有证据，不能代替逐题人工裁决。
        </p>
      )}
      {scoreData && (!isRecognitionReview || !!jobId) && (
        <details className="rounded-xl border border-slate-200 bg-white p-4">
          <summary className="cursor-pointer text-sm font-semibold text-slate-700">人工改分（可选）</summary>
          <p className="mt-3 text-xs text-slate-500">只提交您修改的题目。部分得分会保留；其他未解决的候选仍不计入学情。</p>
          {typeof scoreData.result_hash === "string" ? (
            <div className="mt-3 space-y-3">
              {reviewQuestions.map((question) => {
                const edit = scoreEdits[question.identity];
                const label = `${question.questionId}${question.subQuestionId ? ` (${question.subQuestionId})` : ""}`;
                return <div key={question.identity} className="flex flex-wrap items-end gap-3 rounded-lg bg-slate-50 p-3">
                  <span className="min-w-20 pb-2 text-xs font-semibold">题目 {label}</span>
                  {(["score", "max_score"] as const).map((field) => <label key={field} className="text-xs text-slate-600">
                    {field === "score" ? "得分" : "满分"}
                    <input aria-label={`题目 ${label} ${field === "score" ? "得分" : "满分"}`} type="number" min="0" step="any"
                      className="mt-1 block w-24 rounded border border-slate-200 px-2 py-1.5" disabled={approveMut.isPending}
                      value={edit?.[field] ?? (field === "score" ? question.score ?? "" : question.maxScore ?? "")}
                      onChange={(event) => {
                        setEditingHash((current) => current || String(scoreData.result_hash));
                        setScoreEdits((current) => ({ ...current, [question.identity]: {
                          ...(current[question.identity] || { question_id: question.questionId, sub_question_id: question.subQuestionId,
                            score: String(question.score ?? ""), max_score: String(question.maxScore ?? "") }),
                          [field]: event.target.value,
                        } }));
                      }} />
                  </label>)}
                  {edit && <span className="pb-2 text-xs text-amber-700">将提交人工改分</span>}
                </div>;
              })}
            </div>
          ) : <p className="mt-3 text-xs text-amber-700">此报告暂不支持版本校验，请重新载入或联系管理员升级后端后改分。</p>}
          <Button variant="ghost" size="sm" disabled={approveMut.isPending} onClick={() => {
            setScoreEdits({}); setEditingHash(undefined); setActionError(null);
            void queryClient.invalidateQueries({ queryKey: ["scores", id, jobId || "project"] });
          }}>放弃未提交改分并重新载入</Button>
        </details>
      )}
      {actionError && (
        <div className="flex items-start gap-2.5 rounded-2xl border border-rose-100 bg-rose-50 px-4 py-3 text-xs font-medium text-rose-700">
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
          <span>{actionError}</span>
        </div>
      )}
      {actionMessage && (
        <div className="flex items-start gap-2.5 rounded-2xl border border-emerald-100 bg-emerald-50 px-4 py-3 text-xs font-medium text-emerald-700">
          <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
          <span>{actionMessage}</span>
        </div>
      )}

      {scoreData ? (
        <div className="bg-slate-50/40 rounded-3xl p-1.5 border border-slate-100 shadow-sm">
          <ReportView report={scoreData} project={project} mode="review" />
        </div>
      ) : (
        <div className="text-center py-20 bg-white rounded-3xl border border-slate-200/80 shadow-sm flex flex-col items-center justify-center space-y-3">
          <ClipboardCheck className="w-12 h-12 text-slate-300 stroke-[1.5]" />
          <div className="text-sm font-semibold text-slate-600">暂无评分数据</div>
          <p className="text-xs text-[var(--color-text-muted)]">当前项目下暂无可进行评分审查的答题卡</p>
        </div>
      )}
    </div>
  );
}
