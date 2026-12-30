import MathText from "../MathText";
import type { GenerationPlan, KnowledgeProfile, VariantDetail, VariantQuestion, VariantSolution } from "../../api/questionVariants";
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
      <p className="mt-1 text-xs text-slate-600">{p.point_id ?? p.topic_id} · <MathText text={p.evidence} /></p>
    </details>)}
    {profile.difficulty_basis && <p className="text-xs text-slate-600">难度依据 · <MathText text={profile.difficulty_basis} /></p>}
  </div>;
}

function Plan({ plan }: { plan: GenerationPlan }) {
  const { added, supports, core_method, change_type, reconstruction, insertion, justification } = plan.option;
  return <section className="space-y-2 border border-slate-200 bg-white rounded-card p-5 overflow-x-auto">
    <h2 className="font-bold text-base">命题方案</h2>
    <p>新增次考点 · {added.point_id} <MathText text={added.key_point} /></p>
    <p>关联主考点 · {supports.point_id} <MathText text={supports.key_point} /></p>
    {core_method && <p>核心解法 · <MathText text={core_method} /></p>}
    {change_type && <p>重构类型 · {change_type}</p>}
    {reconstruction && <p>题面重构 · <MathText text={reconstruction} /></p>}
    <p>改编方式 · <MathText text={insertion} /></p>
    <p>选点理由 · <MathText text={justification} /></p>
  </section>;
}

function CheckItem({ label, value }: { label: string; value?: boolean | null }) {
  if (value == null) return null;
  return <div className="inline-flex gap-1.5 items-center">
    <dt>{label}</dt><dd className={value ? "text-emerald-700" : "text-red-700"}>{value ? "通过" : "未通过"}</dd>
  </div>;
}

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
  const audit = check?.audit;
  const planCheck = check?.plan_check;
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
    {result?.plan && <Plan plan={result.plan} />}
    {check && <section className="space-y-4 border border-slate-200 bg-white rounded-card p-5 overflow-x-auto">
      <h2 className="font-bold text-base">验题报告{result.candidate_attempt && " · 第 " + result.candidate_attempt + " 轮"}</h2>
      {planCheck && <dl className="flex gap-3 flex-wrap">
        <CheckItem label="主考点保留" value={planCheck.primary_ok} />
        <CheckItem label="次考点匹配" value={planCheck.secondary_ok} />
        <CheckItem label="新增考点匹配" value={planCheck.added_ok} />
      </dl>}
      {audit && <dl className="flex gap-3 flex-wrap">
        <CheckItem label="答案等价" value={audit.answers_equivalent} />
        <CheckItem label="解答有效" value={audit.solution_valid} />
        {result.plan || audit.scenario_compliant != null
          ? <CheckItem label="条件或运算结构重构" value={audit.scenario_compliant ?? false} />
          : <CheckItem label="情境变化" value={audit.scenario_changed} />}
        <CheckItem label="题面新颖性" value={audit.novelty_sufficient} />
        {audit.source_recoverable_after_added_step != null &&
          <CheckItem label="完成新增步骤后仍区别于原题" value={!audit.source_recoverable_after_added_step} />}
        <CheckItem label="条件完整" value={audit.conditions_complete} />
        <CheckItem label="考点与难度" value={audit.demand_preserved} />
      </dl>}
      {result.generated_question?.scenario_difference && <p>{result.plan ? "改编说明" : "情境变化"} · <MathText text={result.generated_question.scenario_difference} /></p>}
      {check.math_check && <p className="bg-slate-50 rounded-btn p-3">
        <strong>整式校验{mathLabels[check.math_check.status]}</strong> · <MathText text={check.math_check.detail} />
      </p>}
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
