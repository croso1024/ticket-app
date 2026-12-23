import { buildUrl, request, requestWithStatus } from './client'
import type { CursorPage, ImportJob, ImportJobSummary, ImportMode } from './types'

/** 與後端相同，剛好 20MB 的檔案可以上傳。 */
export const MAX_FILE_BYTES = 20 * 1024 * 1024

/** Gateway 收到完整的內容後，最多等待 API 60 秒。 */
const RESPONSE_MS = 60_000
/** 約 0.5 Mbps，為訊號不佳的行動網路。更快的網路不受影響，只是較早完成。 */
const SLOWEST_BYTES_PER_SECOND = 64 * 1024

/** 時間上限包含傳送檔案的時間，因此依大小計算。20MB 為 6 分 20 秒。 */
export const uploadTimeout = (bytes: number) =>
  RESPONSE_MS + Math.ceil(bytes / SLOWEST_BYTES_PER_SECOND) * 1000

const pathOf = (eventId: number, importId: number) => `/events/${eventId}/imports/${importId}`

/** 已有相同檔案的 job 時得到該 job，`isNew` 為 false，因此可安全地重送。`mode` 可能與請求的不同（I3）。 */
export async function createImport(
  eventId: number,
  file: File,
  mode: ImportMode,
  signal?: AbortSignal,
): Promise<{ job: ImportJob; isNew: boolean }> {
  const body = new FormData()
  body.set('mode', mode)
  body.set('file', file)
  const { status, data } = await requestWithStatus<ImportJob>('POST', `/events/${eventId}/imports`, {
    body,
    signal,
    timeoutMs: uploadTimeout(file.size),
  })
  return { job: data, isNew: status === 202 }
}

/** 由新到舊，不含 `errors`。 */
export const listImports = (eventId: number, cursor?: string, signal?: AbortSignal) =>
  request<CursorPage<ImportJobSummary>>('GET', `/events/${eventId}/imports`, {
    query: { cursor },
    signal,
  })

export const getImport = (eventId: number, importId: number, signal?: AbortSignal) =>
  request<ImportJob>('GET', pathOf(eventId, importId), { signal })

/** 完整的錯誤報告。job 結束後才可下載。 */
export const importErrorsUrl = (eventId: number, importId: number) =>
  buildUrl(`${pathOf(eventId, importId)}/errors.csv`)
