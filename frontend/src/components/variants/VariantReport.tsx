import MathText from "../MathText";
import type { KnowledgeProfile, VariantDetail, VariantQuestion, VariantSolution } from "../../api/questionVariants";
import { useQuery } from "@tanstack/react-query";
import { getVariantImage } from "../../api/questionVariants";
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

export default function VariantReport({ job }: { job: VariantDetail }) {
  const { result } = job;
  const check = result?.verification;
  const image = useQuery({
    queryKey: ["question-variant-image", job.job_id],
    queryFn: () => getVariantImage(job.job_id), enabled: Boolean(job.image_url), staleTime: Infinity,
  });
  return <div className="space-y-5 text-sm leading-relaxed [overflow-wrap:anywhere]">
    {(job.image_url || result?.source?.question || result?.question) &&
      <div className="grid lg:grid-cols-2 gap-4">
        <section className="min-w-0 rounded-card bg-white border border-slate-200 p-5 space-y-4 overflow-x-auto">
          <h2 className="font-bold text-base">原题</h2>
          {job.image_url && (image.data ? <ImagePreview blob={image.data} /> :
            <p>{image.isError ? "无法读取原图" : "正在读取原图…"}</p>)}
          {result?.source?.question && <Question question={result.source.question} />}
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
