import { buildUrl, request, requestWithStatus } from './client'
import type { CursorPage, ExportJob } from './types'

const pathOf = (eventId: number, exportId: number) => `/events/${eventId}/exports/${exportId}`

/** 自己對同一活動與時區已有未完成的匯出時，得到該 job，`isNew` 為 false（P6）。 */
export async function createExport(eventId: number, timezone: string) {
  const { status, data } = await requestWithStatus<ExportJob>('POST', `/events/${eventId}/exports`, {
    body: { timezone },
  })
  return { job: data, isNew: status === 202 }
}

/** 由新到舊。Admin 會得到所有人建立的。 */
export const listExports = (eventId: number, cursor?: string, signal?: AbortSignal) =>
  request<CursorPage<ExportJob>>('GET', `/events/${eventId}/exports`, { query: { cursor }, signal })

export const getExport = (eventId: number, exportId: number) =>
  request<ExportJob>('GET', pathOf(eventId, exportId))

/** 任何狀態都可刪除，執行中的會停止（P14）。 */
export const deleteExport = (eventId: number, exportId: number) =>
  request<undefined>('DELETE', pathOf(eventId, exportId))

export const exportFileUrl = (eventId: number, exportId: number) =>
  buildUrl(`${pathOf(eventId, exportId)}/file`)
