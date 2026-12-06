/** 跨期公报证据卷工作流接口封装。 */
import { request } from './client'

export type Json = Record<string, any>

async function call<T = Json>(path: string, init?: RequestInit): Promise<T> {
  const response = await request(path, init)
  const text = await response.text()
  let data: any = null
  try {
    data = text ? JSON.parse(text) : null
  } catch {
    data = text
  }
  if (!response.ok) {
    const detail = data && typeof data === 'object' && 'detail' in data ? data.detail : response.status
    throw new Error(typeof detail === 'string' ? detail : '接口请求失败')
  }
  return data as T
}

function post<T = Json>(path: string, body: Record<string, unknown> = {}): Promise<T> {
  return call<T>(path, { method: 'POST', body: JSON.stringify(body) })
}

/** 触发浏览器下载二进制文件（zip/csv）。 */
export async function downloadFile(path: string, filename: string): Promise<void> {
  const response = await request(path)
  if (!response.ok) throw new Error(`下载失败（${response.status}）`)
  const blob = await response.blob()
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export const evidenceApi = {
  state: () => call<Json>('/api/evidence/state'),
  approveVolume: (volumeNo: string, operator: string) =>
    post<Json>(`/api/evidence/volumes/${encodeURIComponent(volumeNo)}/approve`, { operator }),
  interrupt: (requestId: number, ratio = 0.5, operator = '') =>
    post<Json>(`/api/evidence/downloads/${requestId}/interrupt`, { ratio, operator }),
  retryRequest: (requestId: number, requester: string) =>
    post<Json>(`/api/evidence/downloads/${requestId}/retry`, { 请求人: requester }),
  retryByVolume: (volumeNo: string, requester: string) =>
    post<Json>('/api/evidence/downloads/retry-by-volume', { 卷号: volumeNo, 请求人: requester }),
  confirmReview: (reviewRef: string | number, operator: string) =>
    post<Json>(`/api/evidence/reviews/${encodeURIComponent(String(reviewRef))}/confirm`, { operator }),
  applySupplement: (payload: Record<string, string>) =>
    post<Json>('/api/evidence/supplements', payload),
  receiptCheck: (lateNo: string) =>
    call<Json>(`/api/groundwater/receipt-check?${new URLSearchParams({ 迟报编号: lateNo })}`),
  crosscheck: () => call<Json>('/api/groundwater/evidence-crosscheck'),
  correspondence: (year = '2025', scope = '长江流域') =>
    call<Json>(`/api/evidence/correspondence?${new URLSearchParams({ 公报年份: year, 公报范围: scope })}`),
  verifyCorrespondence: (operator: string) =>
    post<Json>('/api/evidence/correspondence/verify', { operator }),
  downloadFirstPackage: (requestId: number) =>
    downloadFile(`/api/evidence/downloads/${requestId}/content`, `证据卷_${'EV-2025-W1-001'}.zip`),
  downloadPartial: (requestId: number) =>
    downloadFile(`/api/evidence/downloads/${requestId}/content?partial=true`, '断点文件.partial.zip'),
  downloadSupplement: (supplementId: number, volumeNo: string) =>
    downloadFile(`/api/evidence/supplements/${supplementId}/content`, `补卷_${volumeNo}.zip`),
  exportObservations: (volumeNo: string) =>
    downloadFile(`/api/evidence/volumes/${encodeURIComponent(volumeNo)}/export?kind=observations`,
      `${volumeNo}_实际采用观测.csv`),
  exportReceipts: (volumeNo: string) =>
    downloadFile(`/api/evidence/volumes/${encodeURIComponent(volumeNo)}/export?kind=receipts`,
      `${volumeNo}_观测采纳回执.csv`),
}
