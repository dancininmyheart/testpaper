import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { questionTypes, submitProjectVariant, type Submission, type VariantJob, type VariantQuestion } from "../../api/questionVariants";
import Button from "../ui/Button";
import MathText from "../MathText";

export const isActive = (job: VariantJob) => job.status === "queued" || job.status === "running";

const stages: Record<string, string> = {
  ocr: "识别图片", parse: "解析题面", figure_check: "核对图形条件", analyze: "匹配知识点",
  plan: "规划关联考点", generate: "改编新题", verify: "独立解题与校验", export: "整理结果",
};

export function VariantStatus({ job }: { job: VariantJob }) {
  const label = job.status === "queued" ? "排队中" :
    job.status === "running" ? stages[job.stage] || "处理中" :
    job.status === "canceled" ? "已取消" :
    job.outcome === "passed" ? "验题通过" :
    job.outcome === "needs_review" ? "待复核" :
    job.outcome === "verification_failed" ? "验题未通过" : "处理失败";
  const color = isActive(job) ? "bg-primary-light text-primary" :
    job.outcome === "passed" ? "bg-emerald-50 text-emerald-800" :
    job.outcome === "needs_review" ? "bg-amber-50 text-amber-800" : "bg-red-50 text-red-800";
  return <span className={"inline-flex gap-2 items-center rounded-pill px-3 py-1 text-xs font-semibold " + color}>
    {isActive(job) && <span className="w-2 h-2 rounded-full bg-current animate-pulse" />}{label}
  </span>;
}

export function ImagePreview({ blob, alt = "上传的原题" }: { blob: Blob; alt?: string }) {
  const [url, setUrl] = useState("");
  useEffect(() => {
    const next = URL.createObjectURL(blob);
    setUrl(next);
    return () => URL.revokeObjectURL(next);
  }, [blob]);
  return url ? <img className="max-h-64 w-full object-contain rounded-btn" src={url} alt={alt} /> : null;
}

export function useVariantSubmission<T>(submit: (value: T, id: string) => Promise<Submission>) {
  const navigate = useNavigate();
  const client = useQueryClient();
  // Retain the same id on ambiguous network failures, even outside HTTPS.
  const request = useRef<{ input: T; id: string }>();
  const mutation = useMutation({
    mutationFn: (input: T) => {
      if (!request.current || input !== request.current.input) {
        const id = Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2, "0")).join("");
        request.current = { input, id };
      }
      return submit(input, request.current.id);
    },
    onSuccess: () => { void client.invalidateQueries({ queryKey: ["question-variants"], refetchType: "none" }); },
  });
  // Navigate only when the originating control is still mounted.
  const mutate = (input: T) => mutation.mutate(input, {
    onSuccess: ({ job_id }) => navigate("/question-variants/" + encodeURIComponent(job_id)),
  });
  return { ...mutation, mutate };
}

export function QuestionBody({ question }: { question: VariantQuestion }) {
  return <div className="space-y-2 whitespace-pre-wrap overflow-x-auto [overflow-wrap:anywhere]">
    <p><MathText text={question.stem} /></p>
    {question.options.map((text, i) => <p key={i}><MathText text={text} /></p>)}
    {question.subquestions.map((text, i) => <p key={i}>{!/^\s*[（(]\s*\d+\s*[)）]/.test(text) && "（" + (i + 1) + "）"}<MathText text={text} /></p>)}
  </div>;
}

export function QuestionTypeField({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  return <label className="flex items-center gap-3 text-sm">
    题型
    <select required value={value} onChange={e => onChange(e.target.value)} className="rounded-lg border border-slate-300 bg-white px-3 py-2">
      <option value="">请选择题型</option>
      {questionTypes.map(type => <option key={type}>{type}</option>)}
    </select>
  </label>;
}

export function ProjectVariant({ projectId, question }: { projectId: string; question: Record<string, unknown> }) {
  const [open, setOpen] = useState(false);
  const source = question.variant_question as VariantQuestion | null | undefined;
  const raw = source?.type || String(question.question_type || "");
  const [type, setType] = useState(questionTypes.includes(raw) ? raw : raw === "fill" ? "填空题" : raw === "solve" ? "解答题" : "");
  const submit = useVariantSubmission((value: string, id) => submitProjectVariant(projectId, question, value, id));
  if (!open) return <Button size="sm" onClick={() => setOpen(true)}>以题生题</Button>;
  return <div className="rounded-btn bg-primary-light p-4 space-y-3">
    <p className="text-sm text-slate-700">请核对完整题面和题型。若有配图，系统可能读取关联图片以核对图形条件。生成变式题不会改动原卷。</p>
    {source && <div className="text-sm rounded-btn bg-white p-3"><QuestionBody question={source} /></div>}
    <QuestionTypeField value={type} onChange={setType} />
    {submit.error && <p role="alert" className="text-red-700 text-sm">{submit.error.message}</p>}
    <div className="flex gap-2">
      <Button disabled={!type || submit.isPending} onClick={() => submit.mutate(type)}>
        {submit.isPending ? "提交中…" : "确认生成"}
      </Button>
      <Button variant="ghost" disabled={submit.isPending} onClick={() => setOpen(false)}>取消</Button>
    </div>
  </div>;
}
