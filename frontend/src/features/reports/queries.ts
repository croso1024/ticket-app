import { infiniteQueryOptions, useMutation, useQueryClient } from '@tanstack/react-query'

import { ApiError, hasCode } from '@/api/errors'
import { createExport, deleteExport, exportFileUrl, getExport, listExports } from '@/api/exports'
import type { ExportJob } from '@/api/types'
import { itemsOf, refreshCursorList, updateCursorList, type CursorPages } from '@/shared/cursorList'
import { startDownload } from '@/shared/download'

import { exportState, isUnfinished } from './exportState'

const POLL_MS = 1000
const RECOVERY_POLL_MS = 5000

/** 失去報表權限，或活動已被刪除。此時不再查詢。 */
export const isReportsUnavailable = (error: unknown) => hasCode(error, 'forbidden', 'not_found')

export const exportListQuery = (eventId: number) =>
  infiniteQueryOptions({
    queryKey: ['exports', eventId],
    queryFn: ({ pageParam, signal }) => listExports(eventId, pageParam, signal),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    // 每次收到結果後重新判斷，因此最後一個 job 結束後即停止
    refetchInterval: ({ state: { data, error } }) => {
      // 第一次載入失敗時，由使用者重試
      if (data === undefined || isReportsUnavailable(error)) return false
      if (countUnfinished(data) > 0) return POLL_MS
      // 更新失敗後繼續查詢，否則會一直停在過時的內容
      return error !== null && RECOVERY_POLL_MS
    },
  })

const countUnfinished = (data: CursorPages<ExportJob> | undefined) =>
  itemsOf(data).filter(isUnfinished).length

export function useCreateExport(eventId: number) {
  const queryClient = useQueryClient()
  const { queryKey } = exportListQuery(eventId)
  return useMutation({
    mutationFn: (timezone: string) => createExport(eventId, timezone),
    // 送出時未完成的數量，用於判斷「已達上限」的說明是否仍然適用
    onMutate: () => countUnfinished(queryClient.getQueryData(queryKey)),
    onSuccess: ({ job }) => {
      const isListed = itemsOf<ExportJob>(queryClient.getQueryData(queryKey)).some(({ id }) => id === job.id)
      return updateCursorList<ExportJob>(queryClient, queryKey, (jobs, pageIndex) =>
        !isListed && pageIndex === 0
          ? [job, ...jobs]
          : jobs.map((item) => (item.id === job.id ? job : item)),
      )
    },
    // 沒有收到回應時可能已經建立，因此失敗時也重新取得
    onSettled: () => void refreshCursorList(queryClient, queryKey),
  })
}

/** 先確認檔案仍可下載，否則瀏覽器只會顯示下載失敗，沒有原因（U24）。 */
export function useDownloadReport(eventId: number, offset: number) {
  const queryClient = useQueryClient()
  const { queryKey } = exportListQuery(eventId)
  return useMutation({
    mutationFn: async (exportId: number) => {
      const state = exportState(await getExport(eventId, exportId), Date.now() + offset)
      if (state === 'expired') throw new ApiError('export_expired')
      if (state !== 'ready') throw new ApiError('job_not_ready')
      startDownload(exportFileUrl(eventId, exportId))
    },
    onError: () => void refreshCursorList(queryClient, queryKey),
  })
}

export function useDeleteExport(eventId: number) {
  const queryClient = useQueryClient()
  const { queryKey } = exportListQuery(eventId)
  return useMutation({
    mutationFn: async (exportId: number) => {
      try {
        await deleteExport(eventId, exportId)
      } catch (error) {
        // 已被刪除，或 Nginx 重送了這個請求（P14）
        if (!hasCode(error, 'not_found')) throw error
      }
    },
    onSuccess: (_, exportId) =>
      updateCursorList<ExportJob>(queryClient, queryKey, (jobs) =>
        jobs.filter(({ id }) => id !== exportId),
      ),
    onSettled: () => void refreshCursorList(queryClient, queryKey),
  })
}
