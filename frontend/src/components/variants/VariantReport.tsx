import MathText from "../MathText";
import type { KnowledgeProfile, VariantDetail, VariantQuestion, VariantSolution } from "../../api/questionVariants";
import { useQuery } from "@tanstack/react-query";
import { getVariantFigure, getVariantImage } from "../../api/questionVariants";
import { ImagePreview, isActive, QuestionBody } from "./VariantControls";

function Question({ question }: { question: VariantQuestion }) {
  return <div className="space-y-2">
    <span className="font-semibold text-xs text-slate-500">{question.type}</span>
    <QuestionBody question={question} />
  </div>;
}

function Solution({ title, solution }: { title: string; solution: VariantSolution }) {
  return <details className="border-t border-slate-100 pt-3">
    <summary className="font-semibold text-primary cursor-pointer">{title}</summary>
    <ol className="space-y-2 list-decimal ml-5 mt-3">
      {solution.steps.map((step, i) => <li key={i}><MathText text={step} /></li>)}
    </ol>
    <div className="mt-3 p-3 rounded-btn bg-slate-50 font-semibold">
      <span className="text-xs text-slate-500">最终答案</span>
      {solution.answers.map((text, i) => <p key={i}><MathText text={text} /></p>)}
      {!!solution.selected_options?.length && <p>选项 {solution.selected_options.join("、")}</p>}
    </div>
  </details>;
}

function Points({ profile }: { profile: KnowledgeProfile }) {
  return <div className="space-y-2 border-t border-slate-100 pt-3">
    {profile.points.map((p, i) => <details key={i}>
      <summary className="cursor-pointer"><span className="font-semibold text-xs mr-2">{p.role === "primary" ? "主考点" : "必要次考点"}</span>
        <MathText text={p.key_point} />
      </summary>
      <p className="mt-1 text-xs text-slate-600">{p.topic_id} · <MathText text={p.evidence} /></p>
    </details>)}
    {profile.difficulty_basis && <p className="text-xs text-slate-600">难度依据 · <MathText text={profile.difficulty_basis} /></p>}
  </div>;
}

const auditLabels: Record<string, string> = {
  answers_equivalent: "答案等价", solution_valid: "解答有效", scenario_changed: "情境变化",
  conditions_complete: "条件完整", demand_preserved: "解题要求一致",
};
const mathLabels = { verified: "通过", error: "未通过", not_applicable: "未覆盖" };

function SourceImage({ jobId, index }: { jobId: string; index?: number }) {
  const image = useQuery({
    queryKey: ["question-variant-image", jobId, index],
    queryFn: () => index == null ? getVariantImage(jobId) : getVariantFigure(jobId, index),
    staleTime: Infinity,
  });
  const label = index == null ? "上传的原题" : "原题配图 " + (index + 1);
  return <figure className="space-y-2">
    {index != null && <figcaption className="text-xs font-semibold text-slate-600">{label}</figcaption>}
    {image.data ? <ImagePreview blob={image.data} alt={label} /> : image.isError ?
      <p>图片加载失败。<button className="text-primary underline" onClick={() => image.refetch()}>重新加载</button></p> :
      <p className="text-slate-600">正在读取图片…</p>}
  </figure>;
}

function FigureCheck({ job }: { job: VariantDetail }) {
  const check = job.result?.figure_check;
  if (!check) return null;
  const review = check.status === "needs_review";
  return <div className={"space-y-2 rounded-btn p-3 " + (review ? "bg-amber-50 text-amber-900" : "bg-slate-50")}>
    <h3 className="font-semibold">{review ? "图形条件待复核" :
      check.status === "supplemented" ? "从配图补充的条件" : "文字条件已足够"}</h3>
    {!!check.conditions.length && <ul className="list-disc pl-5">
      {check.conditions.map((text, i) => <li key={i}><MathText text={text} /></li>)}
    </ul>}
    {check.issues.filter(text => !job.issues.includes(text)).map((text, i) => <p key={i}><MathText text={text} /></p>)}
    {review && <p>{job.can_revise ? "请点击上方“修订原题副本”，补充缺失的图形条件后重新生成。" :
      job.image_url ? "请重新上传图形和标注清晰的单题图片。" : "请对照原卷核实图形与标注。"}</p>}
  </div>;
}

export default function VariantReport({ job }: { job: VariantDetail }) {
  const { result } = job;
  const check = result?.verification;
  const figures = job.project_figure_urls ?? [];
  return <div className="space-y-5 text-sm leading-relaxed [overflow-wrap:anywhere]">
    {(job.image_url || figures.length > 0 || result?.figure_check || result?.source?.question || result?.question) &&
      <div className="grid lg:grid-cols-2 gap-4">
        <section className="min-w-0 rounded-card bg-white border border-slate-200 p-5 space-y-4 overflow-x-auto">
          <h2 className="font-bold text-base">原题</h2>
          {job.image_url && <SourceImage jobId={job.job_id} />}
          {result?.source?.question && <Question question={result.source.question} />}
          {!!result?.warnings?.length && <details className="text-sm text-slate-600">
            <summary className="cursor-pointer">已自动处理的识别提示</summary>
            <ul className="mt-2 list-disc pl-5 space-y-1">
              {result.warnings.map((text, i) => <li key={i}><MathText text={text} /></li>)}
            </ul>
          </details>}
          {figures.map((_, i) => <SourceImage key={i} jobId={job.job_id} index={i} />)}
          <FigureCheck job={job} />
          {result?.knowledge && <Points profile={result.knowledge} />}
        </section>
        {result?.question ? <section className="min-w-0 rounded-card border border-indigo-200 bg-white p-5 space-y-4 overflow-x-auto">
          <h2 className="font-bold text-base text-primary">
            {job.outcome === "passed" ? "变式题" : "候选题（未通过验题）"}
          </h2>
          <Question question={result.question} />
          {check?.knowledge && <Points profile={check.knowledge} />}
          {result.reference_solution && <Solution title="查看参考解答" solution={result.reference_solution} />}
        </section> : isActive(job) && <p className="m-auto text-slate-600">生成完成后将在这里展示新题。</p>}
      </div>}
    {check && <section className="space-y-4 border border-slate-200 bg-white rounded-card p-5 overflow-x-auto">
      <h2 className="font-bold text-base">验题报告{result.candidate_attempt && " · 第 " + result.candidate_attempt + " 轮"}</h2>
      {check.audit && <dl className="flex gap-3 flex-wrap">
        {Object.entries(auditLabels).map(([key, label]) => <div key={key} className="inline-flex gap-1.5 items-center">
          <dt>{label}</dt><dd className={check.audit![key] ? "text-emerald-700" : "text-red-700"}>{check.audit![key] ? "通过" : "未通过"}</dd>
        </div>)}
      </dl>}
      {result.generated_question?.scenario_difference && <p>情境变化 · <MathText text={result.generated_question.scenario_difference} /></p>}
      <p className="bg-slate-50 rounded-btn p-3">
        <strong>整式校验{mathLabels[check.math_check.status]}</strong> · <MathText text={check.math_check.detail} />
      </p>
      {check.independent?.solution && <Solution title="查看独立解答" solution={check.independent.solution} />}
      <p className="text-xs text-slate-500">模型仅根据新题题面独立求解，再与参考解答核对。整式校验仅适用于支持的表达式，请在使用前复核。</p>
    </section>}
    {!!result?.attempt_summaries?.length && <details className="bg-white border border-slate-200 rounded-card p-4">
      <summary className="font-semibold cursor-pointer">查看各轮验题记录</summary>
      {result.attempt_summaries.map(item => <div key={item.attempt} className="mt-3">
        第 {item.attempt} 轮 · {item.status === "passed" ? "通过" : item.status === "needs_review" ? "待复核" : item.status === "failed" ? "未通过" : "未完成"}
        {item.issues.map((text, i) => <p key={i}><MathText text={text} /></p>)}
      </div>)}
    </details>}
  </div>;
}
