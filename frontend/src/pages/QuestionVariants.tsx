import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowRight, ChevronRight, ImageUp, FileText, Image as ImageIcon } from "lucide-react";
import { Link } from "react-router-dom";
import { listVariants, submitImageVariant } from "../api/questionVariants";
import Button from "../components/ui/Button";
import { ImagePreview, isActive, useVariantSubmission, VariantStatus } from "../components/variants/VariantControls";

function ImageSubmission() {
  const [file, setFile] = useState<File>();
  const [error, setError] = useState("");
  const submit = useVariantSubmission(submitImageVariant);
  function choose(next?: File) {
    if (!next || submit.isPending) return;
    submit.reset();
    const valid = ["image/jpeg", "image/png"].includes(next.type);
    setFile(valid ? next : undefined);
    setError(valid ? "" : "请选择 PNG 或 JPG 格式的图片。");
  }
  return <section aria-label="上传单题" className="bg-white rounded-card border border-slate-200 shadow-premium p-5 sm:p-6 space-y-4">
    <label className="relative rounded-xl bg-slate-50 hover:bg-primary-light border-2 border-dashed border-slate-300 hover:border-primary focus-within:ring-2 focus-within:ring-primary cursor-pointer flex flex-col items-center justify-center gap-3 p-6 text-center min-h-56"
      onDragOver={e => e.preventDefault()} onDrop={e => {
        e.preventDefault();
        if (e.dataTransfer.files.length > 1) {
          setFile(undefined);
          setError("每次只能上传一张图片。");
        } else choose(e.dataTransfer.files[0]);
      }}>
      <input type="file" className="sr-only" aria-label="选择单题图片" accept="image/png,image/jpeg" disabled={submit.isPending}
        onChange={e => { choose(e.currentTarget.files?.[0]); e.currentTarget.value = ""; }} />
      {file ? <>
        <ImagePreview blob={file} />
        <span className="text-xs text-slate-600 break-all">{file.name} · 点击更换</span>
      </> : <>
        <ImageUp size={32} className="text-primary" />
        <span className="font-semibold">拖入单题图片，或<span className="text-primary">点击上传</span></span>
        <span className="text-xs text-slate-500">PNG、JPG 或 JPEG，保留完整题干、选项和配图</span>
      </>}
    </label>
    {(error || submit.error) && <p role="alert" className="text-sm text-red-700">{error || submit.error?.message}</p>}
    <div className="flex flex-wrap items-center gap-3 justify-between">
      <p className="text-sm text-slate-600">一张图仅含一道题，可以包含多个小问。</p>
      <Button disabled={!file || submit.isPending} onClick={() => file && submit.mutate(file)}>
        {submit.isPending ? "提交中…" : "生成变式题"}<ArrowRight size={16} />
      </Button>
    </div>
  </section>;
}

const pageSize = 8;

function History() {
  const [offset, setOffset] = useState(0);
  const records = useQuery({
    queryKey: ["question-variants", offset],
    queryFn: () => listVariants(offset, pageSize + 1),
    refetchInterval: query => query.state.data?.items.some(isActive) ? 4000 : false,
  });
  const items = records.data?.items ?? [];
  return <section aria-label="最近记录">
    <div className="flex justify-between items-center mb-3">
      <h2 className="font-bold">最近记录</h2>
      <Button size="sm" variant="ghost" disabled={records.isFetching} onClick={() => records.refetch()}>刷新</Button>
    </div>
    <div className="bg-white rounded-card border border-slate-200 divide-y divide-slate-100 text-sm">
      {records.isError && <p role="alert" className="p-5 text-red-700">{records.error.message}</p>}
      {records.isPending && <p className="p-5 text-slate-600">正在读取记录…</p>}
      {records.isSuccess && !items.length && <p className="p-5 text-slate-600">暂无记录。提交后可在这里查看进度和验题结果。</p>}
      {items.slice(0, pageSize).map(job => {
        const Icon = job.project_id ? FileText : ImageIcon;
        return <Link key={job.job_id} to={"/question-variants/" + job.job_id}
          className="flex items-center gap-3 sm:gap-4 p-4 hover:bg-slate-50 rounded-btn">
          <Icon className="hidden sm:block text-slate-500" size={18} />
          <span className="flex-1 min-w-0">
            <span className="block truncate font-semibold">{job.project_id ? "项目试题 · " + job.question_id : "单题图片"} · {job.job_id.slice(-6)}</span>
            <time className="block mt-1 text-xs text-slate-500">{new Date(job.created_at).toLocaleString("zh-CN")}</time>
          </span>
          <VariantStatus job={job} /><ChevronRight className="text-slate-400" size={16} />
        </Link>;
      })}
    </div>
    {(offset > 0 || items.length > pageSize) && <div className="flex justify-end gap-2 mt-3">
      <Button size="sm" variant="ghost" disabled={!offset} onClick={() => setOffset(offset - pageSize)}>上一页</Button>
      <Button size="sm" variant="ghost" disabled={items.length <= pageSize} onClick={() => setOffset(offset + pageSize)}>下一页</Button>
    </div>}
  </section>;
}

export default function QuestionVariants() {
  return <div className="space-y-6 text-slate-800">
    <header className="flex flex-wrap justify-between items-center gap-3">
      <div>
        <h1 className="text-xl font-extrabold">以题生题</h1>
        <p className="text-sm text-slate-600 mt-2">保留原题至少一个主考点，新增至少一个解题必需的关联考点，保持难度基本稳定。新题生成后会独立验题。</p>
      </div>
      <Link to="/projects" className="flex gap-2 items-center text-primary text-sm font-medium">从项目试题中选择 <ArrowRight size={16} /></Link>
    </header>
    <ImageSubmission />
    <History />
  </div>;
}
