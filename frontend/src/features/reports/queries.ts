import {
  infiniteQueryOptions,
  noop,
  useMutation,
  useQueryClient,
  type InfiniteData,
  type QueryClient,
} from '@tanstack/react-query'

import { ApiError, hasCode } from '@/api/errors'
import { createExport, deleteExport, exportFileUrl, getExport, listExports } from '@/api/exports'
import type { CursorPage, ExportJob } from '@/api/types'
import { startDownload } from '@/shared/download'

import { exportState, isUnfinished } from './exportState'

const POLL_MS = 1000
const RECOVERY_POLL_MS = 5000

type ExportPages = InfiniteData<CursorPage<ExportJob>, string | undefined>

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

const jobsOf = (data: ExportPages | undefined) => data?.pages.flatMap((page) => page.items) ?? []

const countUnfinished = (data: ExportPages | undefined) => jobsOf(data).filter(isUnfinished).length

/** 正在「載入更多」時的 query。取消後不會自動重做，使用者的點擊就會失效。 */
function findLoadingMore(queryClient: QueryClient, eventId: number) {
  const query = queryClient.getQueryCache().find({ queryKey: exportListQuery(eventId).queryKey })
  const isLoadingMore = query?.state.fetchStatus === 'fetching' && query.state.fetchMeta?.fetchMore
  return isLoadingMore ? query : undefined
}

/**
 * 修改已顯示的列表。先取消進行中的查詢，否則操作之前的內容會覆蓋這次的結果。
 *
 * 不可只依賴之後的重新取得：第一次載入尚未完成時，它會沿用進行中的查詢。
 */
async function updateJobs(
  queryClient: QueryClient,
  eventId: number,
  update: (jobs: ExportJob[], pageIndex: number) => ExportJob[],
): Promise<void> {
  const { queryKey } = exportListQuery(eventId)
  const loadingMore = findLoadingMore(queryClient, eventId)
  await queryClient.cancelQueries({ queryKey })
  queryClient.setQueryData(
    queryKey,
    (data) =>
      data && {
        ...data,
        pages: data.pages.map((page, index) => ({ ...page, items: update(page.items, index) })),
      },
  )
  loadingMore?.fetch(undefined, { meta: { fetchMore: { direction: 'forward' } } }).catch(noop)
}

async function refreshExports(queryClient: QueryClient, eventId: number): Promise<void> {
  // 重新取得會取消「載入更多」，因此先等它結束。進行中時 fetch 只回傳同一個 promise
  await findLoadingMore(queryClient, eventId)?.fetch().catch(noop)
  await queryClient.invalidateQueries({ queryKey: exportListQuery(eventId).queryKey })
}

export function useCreateExport(eventId: number) {
  const queryClient = useQueryClient()
  const { queryKey } = exportListQuery(eventId)
  return useMutation({
    mutationFn: (timezone: string) => createExport(eventId, timezone),
    // 送出時未完成的數量，用於判斷「已達上限」的說明是否仍然適用
    onMutate: () => countUnfinished(queryClient.getQueryData(queryKey)),
    onSuccess: ({ job }) => {
      const isListed = jobsOf(queryClient.getQueryData(queryKey)).some(({ id }) => id === job.id)
      return updateJobs(queryClient, eventId, (jobs, pageIndex) =>
        !isListed && pageIndex === 0
          ? [job, ...jobs]
          : jobs.map((item) => (item.id === job.id ? job : item)),
      )
    },
    // 沒有收到回應時可能已經建立，因此失敗時也重新取得
    onSettled: () => void refreshExports(queryClient, eventId),
  })
}

/** 先確認檔案仍可下載，否則瀏覽器只會顯示下載失敗，沒有原因（U24）。 */
export function useDownloadReport(eventId: number, offset: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (exportId: number) => {
      const state = exportState(await getExport(eventId, exportId), Date.now() + offset)
      if (state === 'expired') throw new ApiError('export_expired')
      if (state !== 'ready') throw new ApiError('job_not_ready')
      startDownload(exportFileUrl(eventId, exportId))
    },
    onError: () => void refreshExports(queryClient, eventId),
  })
}

export function useDeleteExport(eventId: number) {
  const queryClient = useQueryClient()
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
      updateJobs(queryClient, eventId, (jobs) => jobs.filter(({ id }) => id !== exportId)),
    onSettled: () => void refreshExports(queryClient, eventId),
  })
}
