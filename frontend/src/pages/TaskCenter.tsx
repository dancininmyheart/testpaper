import { useCallback, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import Badge from "../components/ui/Badge";
import Button from "../components/ui/Button";
import EmptyState from "../components/layout/EmptyState";
import {
  cancelBatchPending,
  createBatch,
  downloadBatchReportsZip,
  downloadBatchSummary,
  getBatchProgress,
  listBatches,
  retryBatchFailed,
} from "../api/batches";
import type { BatchProgress, BatchStatus } from "../api/types";
import { STATUS_LABELS } from "../api/types";

const POLL_INTERVAL_MS = 3000;

const STATUS_BADGE_COLOR: Record<BatchStatus, "green" | "purple" | "gray" | "yellow" | "red"> = {
  queued: "gray",
  running: "purple",
  succeeded: "green",
  partial: "yellow",
  failed: "red",
  canceled: "gray",
};

function BatchProgressBar({ progress }: { progress: BatchProgress }) {
  const pct = Math.round(progress.progress * 100);
  const inflight = progress.queued + progress.running;
  const barColor =
    progress.status === "failed"
      ? "bg-danger"
      : progress.status === "partial"
        ? "bg-amber-500"
        : progress.status === "succeeded"
          ? "bg-emerald-500"
          : "bg-primary";
  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between text-xs text-[var(--color-text-secondary)]">
        <span>
          成功 {progress.succeeded} · 失败 {progress.failed}
          {inflight > 0 ? ` · 进行中 ${inflight}` : ""}
          {progress.canceled > 0 ? ` · 已取消 ${progress.canceled}` : ""} / 共 {progress.total}
        </span>
        <span className="font-mono">{pct}%</span>
      </div>
      <div className="h-2 w-full rounded-pill bg-gray-100 overflow-hidden">
        <div
          className={`h-full ${barColor} transition-all duration-500`}
          style={{ width: `${pct}%` }}
        />
      </div>
    </div>
  );
}

function BatchCard({
  progress,
  onChanged,
}: {
  progress: BatchProgress;
  onChanged: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const inflight = progress.queued + progress.running > 0;
  const hasFailed = progress.failed > 0 || progress.canceled > 0;
  const hasSucceeded = progress.succeeded > 0;

  const handleRetry = useCallback(async () => {
    setBusy(true);
    setActionError(null);
    try {
      await retryBatchFailed(progress.batch_id);
      onChanged();
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "重试失败");
    } finally {
      setBusy(false);
    }
  }, [progress.batch_id, onChanged]);

  const handleCancel = useCallback(async () => {
    setBusy(true);
    setActionError(null);
    try {
      await cancelBatchPending(progress.batch_id);
      onChanged();
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "取消失败");
    } finally {
      setBusy(false);
    }
  }, [progress.batch_id, onChanged]);

  const handleDownloadSummary = useCallback(async () => {
    setDownloading(true);
    setDownloadError(null);
    try {
      await downloadBatchSummary(progress.batch_id);
    } catch (e) {
      setDownloadError(e instanceof Error ? e.message : "下载失败");
    } finally {
      setDownloading(false);
    }
  }, [progress.batch_id]);

  const handleDownloadZip = useCallback(async () => {
    setDownloading(true);
    setDownloadError(null);
    try {
      await downloadBatchReportsZip(progress.batch_id);
    } catch (e) {
      setDownloadError(e instanceof Error ? e.message : "下载失败");
    } finally {
      setDownloading(false);
    }
  }, [progress.batch_id]);

  return (
    <div className="rounded-card border border-[var(--color-border)] bg-white p-4 space-y-3">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <Badge color={STATUS_BADGE_COLOR[progress.status]}>
            {STATUS_LABELS[progress.status] ?? progress.status}
          </Badge>
          <span className="text-xs text-[var(--color-text-muted)] truncate font-mono">
            {progress.batch_id}
          </span>
        </div>
        <div className="flex items-center gap-2 shrink-0">
          {hasSucceeded && (
            <>
              <Button
                size="sm"
                variant="secondary"
                disabled={downloading}
                onClick={handleDownloadSummary}
              >
                汇总 JSON
              </Button>
              <Button
                size="sm"
                variant="secondary"
                disabled={downloading}
                onClick={handleDownloadZip}
              >
                报告打包 ZIP
              </Button>
            </>
          )}
          {hasFailed && (
            <Button size="sm" variant="secondary" disabled={busy} onClick={handleRetry}>
              重试失败项
            </Button>
          )}
          {inflight && (
            <Button size="sm" variant="ghost" disabled={busy} onClick={handleCancel}>
              取消未开始
            </Button>
          )}
        </div>
      </div>
      {downloadError && <div className="text-xs text-red-500">{downloadError}</div>}
      {actionError && <div role="alert" className="text-xs text-red-500">{actionError}</div>}
      <BatchProgressBar progress={progress} />
      <details className="text-xs">
        <summary className="cursor-pointer text-[var(--color-text-secondary)]">
          查看明细（{progress.students.length} 位学生）
        </summary>
        <ul className="mt-2 space-y-1 max-h-48 overflow-auto">
          {progress.students.map((s) => (
            <li key={s.job_id} className="flex items-center justify-between gap-2">
              <span className="font-mono text-[var(--color-text-secondary)]">{s.student_id}</span>
              <span
                className={
                  s.status === "succeeded"
                    ? "text-emerald-600"
                    : s.status === "failed" || s.status === "canceled"
                      ? "text-red-500"
                      : "text-[var(--color-text-secondary)]"
                }
              >
                {STATUS_LABELS[s.status] ?? s.status}
                {s.error_message ? ` · ${s.error_message.slice(0, 40)}` : ""}
              </span>
            </li>
          ))}
        </ul>
      </details>
    </div>
  );
}

function BatchProgressCard({ batchId }: { batchId: string }) {
  const { data: progress, error, isLoading, refetch } = useQuery({
    queryKey: ["batch-progress", batchId],
    queryFn: () => getBatchProgress(batchId),
    refetchInterval: (query) => {
      const data = query.state.data;
      return data && data.queued + data.running > 0 ? POLL_INTERVAL_MS : false;
    },
  });
  return (
    <div className="space-y-2">
      {error && <div role="alert" className="flex items-center gap-2 text-xs text-red-500">
        <span>{batchId}：{error.message}</span>
        <Button size="sm" variant="ghost" onClick={() => void refetch()}>刷新此批次</Button>
      </div>}
      {progress ? <BatchCard progress={progress} onChanged={() => void refetch()} /> :
        isLoading ? <div className="text-xs text-[var(--color-text-secondary)]">{batchId} 加载中…</div> : null}
    </div>
  );
}

export default function TaskCenter() {
  const queryClient = useQueryClient();
  const { data: batches = [], isLoading: loading, error: listError, refetch: refresh } = useQuery({
    queryKey: ["batches"],
    queryFn: () => listBatches(20),
  });
  const [uploading, setUploading] = useState(false);
  const [inputMode, setInputMode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [studentIdMapText, setStudentIdMapText] = useState("");
  const [showStudentIdMap, setShowStudentIdMap] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  const handleUpload = useCallback(async () => {
    const file = fileRef.current?.files?.[0];
    if (!file) {
      setError("请先选择 zip 文件");
      return;
    }
    // 解析可选的学号映射 JSON（容错：空字符串跳过，非法 JSON 报错）
    let studentIdMap: Record<string, string> | undefined;
    const trimmed = studentIdMapText.trim();
    if (trimmed) {
      try {
        const parsed = JSON.parse(trimmed);
        if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
          throw new Error("必须是 JSON 对象");
        }
        const cleaned: Record<string, string> = {};
        for (const [k, v] of Object.entries(parsed as Record<string, unknown>)) {
          if (typeof k === "string" && typeof v === "string" && k.trim() && v.trim()) {
            cleaned[k.trim()] = v.trim();
          }
        }
        if (Object.keys(cleaned).length > 0) studentIdMap = cleaned;
      } catch (e) {
        setError(
          `学号映射格式错误：${e instanceof Error ? e.message : "JSON 解析失败"}`,
        );
        return;
      }
    }
    setUploading(true);
    setError(null);
    try {
      const progress = await createBatch({
        batchFile: file,
        inputMode: inputMode || undefined,
        studentIdMap,
      });
      queryClient.setQueryData(["batch-progress", progress.batch_id], progress);
      await queryClient.invalidateQueries({ queryKey: ["batches"] });
      if (fileRef.current) fileRef.current.value = "";
      setStudentIdMapText("");
      setShowStudentIdMap(false);
    } catch (e) {
      setError(e instanceof Error ? e.message : "上传失败");
    } finally {
      setUploading(false);
    }
  }, [inputMode, studentIdMapText, queryClient]);

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between gap-2">
        <h1 className="text-lg font-bold text-[var(--color-text)]">任务中心</h1>
        <Button size="sm" variant="secondary" onClick={() => {
          void refresh();
          void queryClient.invalidateQueries({ queryKey: ["batch-progress"] });
        }}>刷新任务列表</Button>
      </div>

      <div className="rounded-card border border-[var(--color-border)] bg-white p-4 space-y-3">
        <div className="flex items-center gap-2">
          <span className="text-sm font-medium text-[var(--color-text)]">批量上传试卷</span>
        </div>
        <p className="text-xs text-[var(--color-text-secondary)] leading-relaxed">
          打包一个 zip：根目录放以学号命名的文件夹（如 <code>20240001/</code>），每个文件夹内放该学生的答题卡图片或 PDF。
          全班共享的试卷和标准答案放在 <code>_shared/</code> 目录下。
        </p>
        <div className="flex flex-wrap items-center gap-2">
          <input
            ref={fileRef}
            type="file"
            accept=".zip,application/zip"
            className="text-xs file:mr-3 file:px-3 file:py-1.5 file:rounded-btn file:border-0 file:bg-primary-light file:text-primary file:cursor-pointer"
          />
          <select
            value={inputMode}
            onChange={(e) => setInputMode(e.target.value)}
            className="text-xs px-2 py-1.5 rounded-btn border border-[var(--color-border)] bg-white"
          >
            <option value="">自动推断场景</option>
            <option value="paper_answer_with_key">试卷+答题卡+标准答案</option>
            <option value="paper_answer_auto_key">试卷+答题卡（自动生成答案）</option>
            <option value="paper_same_page">同卷作答</option>
            <option value="pre_split_questions">手动切题</option>
          </select>
          <Button size="sm" disabled={uploading} onClick={handleUpload}>
            {uploading ? "上传解析中…" : "开始批量分析"}
          </Button>
        </div>
        <div className="text-xs">
          <button
            type="button"
            className="text-[var(--color-text-secondary)] hover:text-primary"
            onClick={() => setShowStudentIdMap((v) => !v)}
          >
            {showStudentIdMap ? "▾" : "▸"} 学号映射（可选，用于把文件夹名映射为正式学号）
          </button>
          {showStudentIdMap && (
            <div className="mt-2 space-y-1">
              <textarea
                value={studentIdMapText}
                onChange={(e) => setStudentIdMapText(e.target.value)}
                placeholder={'例如：\n{\n  "01": "20240001",\n  "02": "20240002"\n}'}
                rows={5}
                className="w-full font-mono text-xs px-2 py-1.5 rounded-btn border border-[var(--color-border)] bg-white resize-y"
              />
              <p className="text-[var(--color-text-muted)] leading-relaxed">
                key 为 zip 内的文件夹名，value 为要落库的正式学号。也可在 zip 内放
                <code> manifest.json</code> 实现同样的映射（二者同时存在时此处的映射优先）。
              </p>
            </div>
          )}
        </div>
        {error && <div className="text-xs text-red-500">{error}</div>}
      </div>

      <div className="space-y-3">
        {listError && <div role="alert" className="text-xs text-red-500">{listError.message}</div>}
        {loading && batches.length === 0 ? (
          <div className="text-sm text-[var(--color-text-secondary)]">加载中…</div>
        ) : batches.length === 0 ? (
          <EmptyState icon="📝" title="暂无任务" description="上传批量试卷 zip 后将在这里展示进度" />
        ) : (
          batches.map((b) => <BatchProgressCard key={b.batch_id} batchId={b.batch_id} />)
        )}
      </div>
    </div>
  );
}
