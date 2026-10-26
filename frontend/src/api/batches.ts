import type { BatchProgress, BatchSummary } from "./types";
import { apiGet, apiPost, apiPostForm, apiGetBlob } from "./client";

export interface CreateBatchPayload {
  batchFile: File;
  inputMode?: string;
  visionProfile?: string;
  textProfile?: string;
  templateJobId?: string;
  /** 学号映射 {目录名: 正式学号}，覆盖 zip 内文件夹名 */
  studentIdMap?: Record<string, string>;
}

/** 上传 zip 创建批量分析任务，返回初始进度（含每个学生的 job_id）。 */
export async function createBatch(
  payload: CreateBatchPayload,
): Promise<BatchProgress> {
  const form = new FormData();
  form.append("batch_file", payload.batchFile);
  if (payload.inputMode) form.append("input_mode", payload.inputMode);
  if (payload.visionProfile) form.append("vision_profile", payload.visionProfile);
  if (payload.textProfile) form.append("text_profile", payload.textProfile);
  if (payload.templateJobId) form.append("template_job_id", payload.templateJobId);
  if (payload.studentIdMap && Object.keys(payload.studentIdMap).length > 0) {
    form.append("student_id_map", JSON.stringify(payload.studentIdMap));
  }
  return apiPostForm("/analysis/batches", form);
}

/** 查询批量任务整体进度（含每个学生的实时状态）。 */
export async function getBatchProgress(batchId: string): Promise<BatchProgress> {
  return apiGet<BatchProgress>(`/analysis/batches/${encodeURIComponent(batchId)}`);
}

/** 列出当前用户的批量任务摘要。 */
export async function listBatches(limit = 20): Promise<BatchSummary[]> {
  const data = await apiGet<{ items: BatchSummary[] }>(`/analysis/batches?limit=${limit}`);
  return data.items;
}

/** 一键重试批量任务中所有失败/已取消的 job。 */
export async function retryBatchFailed(batchId: string): Promise<{ retried: number; job_ids: string[] }> {
  return apiPost(`/analysis/batches/${encodeURIComponent(batchId)}/retry-failed`);
}

/** 取消批量任务中尚未开始（queued）的 job。 */
export async function cancelBatchPending(batchId: string): Promise<{ canceled: number; job_ids: string[] }> {
  return apiPost(`/analysis/batches/${encodeURIComponent(batchId)}/cancel`);
}

/** 下载批次汇总 JSON（整体统计 + 每位学生得分 + 每题正确率）。 */
export async function downloadBatchSummary(batchId: string): Promise<void> {
  const blob = await apiGetBlob(
    `/analysis/batches/${encodeURIComponent(batchId)}/summary.json`,
  );
  triggerBrowserDownload(blob, `summary_${batchId}.json`);
}

/** 下载批次报告压缩包（每学生 JSON+PDF + 顶层 summary.json）。 */
export async function downloadBatchReportsZip(
  batchId: string,
  options?: { includePdf?: boolean },
): Promise<void> {
  const includePdf = options?.includePdf !== false;
  const url = `/analysis/batches/${encodeURIComponent(batchId)}/reports.zip${
    includePdf ? "" : "?include_pdf=0"
  }`;
  const blob = await apiGetBlob(url);
  triggerBrowserDownload(blob, `reports_${batchId}.zip`);
}

/** 触发浏览器原生下载（避免 SPA 内新窗口跳转）。 */
function triggerBrowserDownload(blob: Blob, filename: string): void {
  const objectUrl = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = objectUrl;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  document.body.removeChild(anchor);
  // 释放对象 URL，避免内存泄漏
  setTimeout(() => URL.revokeObjectURL(objectUrl), 0);
}
