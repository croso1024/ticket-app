import type { ExportJob } from '@/api/types'
import { useServerClock } from '@/shared/time/serverClock'

/** 畫面上的狀態。`saving` 與 `expired` 不是 API 的狀態，由筆數與期限判斷。 */
export type ExportState = 'pending' | 'running' | 'saving' | 'ready' | 'failed' | 'expired'

export const STATE_NAMES: Record<ExportState, string> = {
  pending: '等待中',
  running: '產生中',
  saving: '正在保存檔案',
  ready: '可下載',
  failed: '失敗',
  expired: '已過期',
}

export const isUnfinished = ({ status }: ExportJob) => status === 'pending' || status === 'running'

export function exportState(job: ExportJob, serverNow: number): ExportState {
  switch (job.status) {
    case 'running':
      // 全部寫入後仍需數秒壓縮與保存。沒有訂單時兩者都是 0
      return job.total_rows !== null && job.processed_rows >= job.total_rows ? 'saving' : 'running'
    case 'succeeded':
      return job.expires_at !== null && serverNow >= Date.parse(job.expires_at) ? 'expired' : 'ready'
    default:
      return job.status
  }
}

/** 頁面開啟期間到達期限時也會改變。 */
export const useExportState = (job: ExportJob, offset: number) =>
  useServerClock(offset, (serverNow) => exportState(job, serverNow))

/** 無條件捨去，因此產生中不會顯示 100%。還不知道總數時為 `null`。 */
export function exportPercent({ processed_rows, total_rows }: ExportJob): number | null {
  return total_rows ? Math.floor((processed_rows / total_rows) * 100) : null
}
