import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useMutation, useQuery } from "@tanstack/react-query";
import { ArrowLeft, Download, RefreshCw } from "lucide-react";
import { exportVariant, getVariant, questionTypes, retryVariant, type VariantDetail, type VariantQuestion } from "../api/questionVariants";
import Button from "../components/ui/Button";
import MathText from "../components/MathText";
import { isActive, QuestionTypeField, useVariantSubmission, VariantStatus } from "../components/variants/VariantControls";
import VariantReport from "../components/variants/VariantReport";

const inputStyle = "w-full border border-slate-300 rounded-btn p-3 mt-1 text-sm";

function Revision({ original, onSubmit, busy }: {
  original: VariantQuestion; onSubmit: (q: VariantQuestion) => void; busy: boolean;
}) {
  const [draft, setDraft] = useState(() => ({
    ...original, type: questionTypes.includes(original.type) ? original.type : "",
  }));
  return <form onSubmit={e => { e.preventDefault(); onSubmit(draft); }} className="space-y-4 text-sm">
    <p>请补全题面和图形条件，可以保留“如图”等表述。提交后会重新核对图形条件、生成并验题，原题和历史记录保持不变。</p>
    <QuestionTypeField value={draft.type} onChange={type => setDraft({ ...draft, type })} />
    <label className="block">题干
      <textarea className={inputStyle} rows={4} required value={draft.stem}
        onChange={e => setDraft({ ...draft, stem: e.target.value })} />
    </label>
    {(["options", "subquestions"] as const).map(field => {
      const label = field === "options" ? "选项" : "小问";
      const rows = draft[field];
      return <fieldset key={field} className="space-y-1">
        <legend>{label}</legend>
        {rows.map((row, i) => <div key={i} className="flex gap-2 items-center">
          <textarea required className={inputStyle} rows={2} aria-label={label + (i + 1)} value={row}
            onChange={e => setDraft({ ...draft, [field]: rows.map((v, j) => i === j ? e.target.value : v) })} />
          <Button type="button" variant="ghost" className="shrink-0" aria-label={"移除" + label + (i + 1)}
            onClick={() => setDraft({ ...draft, [field]: rows.filter((_, j) => j !== i) })}>移除</Button>
        </div>)}
        <Button type="button" size="sm" variant="secondary" onClick={() => setDraft({ ...draft, [field]: [...rows, ""] })}>添加{label}</Button>
      </fieldset>;
    })}
    <Button disabled={busy || !draft.stem.trim()}>{busy ? "提交中…" : "按修订后的题面生成"}</Button>
  </form>;
}

function VariantActions({ job }: { job: VariantDetail }) {
  const [editing, setEditing] = useState(false);
  const retry = useVariantSubmission((question: VariantQuestion | undefined, id) => retryVariant(job.job_id, id, question));
  const download = useMutation({
    mutationFn: (format: "md" | "json") => exportVariant(job.job_id, format),
    onSuccess: (blob, format) => {
      const link = document.createElement("a");
      link.href = URL.createObjectURL(blob);
      link.download = "变式题-" + job.job_id + "." + format;
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    },
  });
  const canExport = job.can_export && job.outcome === "passed" && job.status === "succeeded";
  const original = job.can_revise && job.result?.source?.question;
  if (!job.can_retry && !canExport && !original) return null;
  return <div className="space-y-4">
    <div className="flex flex-wrap gap-3">
      {canExport && (["md", "json"] as const).map(format =>
        <Button key={format} variant={format === "md" ? "primary" : "secondary"}
          disabled={download.isPending} onClick={() => download.mutate(format)}>
          <Download size={15} />导出 {format === "md" ? "Markdown" : "JSON"}
        </Button>)}
      {job.can_retry && !editing && <Button disabled={retry.isPending} variant={canExport ? "ghost" : "primary"}
        onClick={() => retry.mutate(undefined)}><RefreshCw size={15} />{retry.isPending ? "提交中…" : "重新生成"}</Button>}
      {original && <Button variant="secondary" disabled={retry.isPending} onClick={() => setEditing(!editing)}>
        {editing ? "取消修订" : "修订原题副本"}
      </Button>}
    </div>
    {editing && original && <Revision original={original} onSubmit={retry.mutate} busy={retry.isPending} />}
    {(retry.error || download.error) && <p role="alert" className="text-sm text-red-700">{retry.error?.message || "下载失败，请刷新后重试。"}</p>}
  </div>;
}

export default function QuestionVariantDetail() {
  const { jobId = "" } = useParams();
  const query = useQuery({
    queryKey: ["question-variant", jobId],
    queryFn: () => getVariant(jobId),
    refetchInterval: q => q.state.data && isActive(q.state.data) && !q.state.error ? 2500 : false,
  });
  const job = query.data;
  return <div className="space-y-5 text-slate-800">
    <nav className="flex flex-wrap gap-4 items-center text-sm text-primary">
      <Link to="/question-variants" className="inline-flex items-center gap-2"><ArrowLeft size={16} />以题生题</Link>
      {job?.project_id && <Link to={"/projects/" + job.project_id + "/review"}>查看项目试题</Link>}
      {job?.parent_job_id && <Link to={"/question-variants/" + job.parent_job_id}>上次生成记录</Link>}
    </nav>
    {query.isPending && <p role="status">正在读取生成记录…</p>}
    {query.isError && <p role="alert">{query.error.message} <Button variant="secondary" onClick={() => query.refetch()}>重新加载</Button></p>}
    {job && !query.isError && <>
      <header className="bg-white rounded-card border border-slate-200 shadow-premium p-5 space-y-4">
        <div role="status" className="flex gap-3 flex-wrap items-center">
          <h1 className="text-xl font-bold">单题改编{job.question_id && " · " + job.question_id}</h1>
          <VariantStatus job={job} />
          {job.attempts > 0 && <span className="text-sm text-slate-600">{job.attempts} 轮生成</span>}
        </div>
        {isActive(job) && <p className="text-sm text-slate-600">任务在后台执行，可以离开本页，稍后从最近记录查看。</p>}
        {!!job.issues?.length && <div className="rounded-btn bg-amber-50 text-amber-900 text-sm p-4 space-y-1 [overflow-wrap:anywhere]">
          {job.issues.map((issue, i) => <p key={i}><MathText text={issue} /></p>)}
          {job.image_url && <Link to="/question-variants" className="underline inline-block">更换图片</Link>}
        </div>}
        {!isActive(job) && <VariantActions job={job} key={job.job_id} />}
      </header>
      <VariantReport job={job} key={job.job_id} />
    </>}
  </div>;
}
