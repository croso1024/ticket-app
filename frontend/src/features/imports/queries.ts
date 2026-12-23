import {
  infiniteQueryOptions,
  queryOptions,
  useInfiniteQuery,
  useMutation,
  useQueryClient,
  type QueryClient,
} from '@tanstack/react-query'
import { useEffect, useRef } from 'react'

import { ApiError, hasCode } from '@/api/errors'
import { createImport, getImport, listImports } from '@/api/imports'
import type { ImportJobSummary, ImportMode } from '@/api/types'
import { revalidateSession } from '@/features/auth/session'
import { eventQuery } from '@/features/events/queries'
import { layoutKey } from '@/features/seats/queries'
import { itemsOf, refreshCursorList, updateCursorList } from '@/shared/cursorList'

import { isImportUnavailable, isUnfinished } from './importState'
import { importListKey, importsKey, uploadKey } from './keys'

const POLL_MS = 1000
const RECOVERY_POLL_MS = 5000

export const importListQuery = (eventId: number) =>
  infiniteQueryOptions({
    queryKey: importListKey(eventId),
    queryFn: ({ pageParam, signal }) => listImports(eventId, pageParam, signal),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    // 每次收到結果後重新判斷，因此匯入結束後即停止
    refetchInterval: ({ state: { data, error } }) => {
      if (isImportUnavailable(error)) return false
      if (itemsOf(data).some(isUnfinished)) return POLL_MS
      // 更新失敗後繼續查詢，否則會一直看不到進行中的匯入
      return error !== null && RECOVERY_POLL_MS
    },
  })

/** 包含錯誤列的單一結果。結束後不再改變。 */
export const importQuery = (eventId: number, importId: number) =>
  queryOptions({
    queryKey: [...importsKey(eventId), 'detail', importId],
    queryFn: ({ signal }) => getImport(eventId, importId, signal),
    staleTime: ({ state: { data } }) => (data?.finished_at ? Infinity : 0),
  })

/** 匯入紀錄，包含其他人開始的。有未完成的匯入時每秒更新。 */
export function useImports(eventId: number) {
  const queryClient = useQueryClient()
  const list = useInfiniteQuery(importListQuery(eventId))
  const jobs = list.data && itemsOf(list.data)
  // 一次只有一個匯入，因此寫入新的座位後，最近一次寫入的 job 必定改變
  const lastImportedId = jobs?.find(({ imported_count }) => imported_count > 0)?.id
  useEffect(() => {
    // 發布視窗與活動頁才會看到新的座位
    if (lastImportedId !== undefined) {
      void queryClient.invalidateQueries({ queryKey: layoutKey(eventId) })
    }
  }, [queryClient, eventId, lastImportedId])
  const { error } = list
  useEffect(() => {
    if (hasCode(error, 'forbidden')) revalidateSession(queryClient)
  }, [queryClient, error])
  return { list, jobs }
}

/** 選擇之後，檔案已被修改、移動或刪除。瀏覽器只會回報無法連線，因此送出前先檢查。 */
export const FILE_UNREADABLE = 'file_unreadable'

async function ensureReadable(file: File): Promise<void> {
  try {
    await file.slice(0, 1).arrayBuffer()
  } catch (cause) {
    throw new ApiError(FILE_UNREADABLE, { cause })
  }
}

export interface ImportInput {
  file: File
  mode: ImportMode
}

interface ImportResult {
  job: ImportJobSummary
  isNew: boolean
}

export function useCreateImport(eventId: number) {
  const queryClient = useQueryClient()
  const mutationKey = uploadKey(eventId)
  const listKey = importListKey(eventId)
  const controller = useRef<AbortController>(null)
  // 離開頁面後不會再有人看到結果，因此中斷上傳
  useEffect(() => () => controller.current?.abort(), [])

  const mutation = useMutation<ImportResult, Error, ImportInput>({
    mutationKey,
    mutationFn: async (input) => {
      const { signal } = (controller.current = new AbortController())
      await ensureReadable(input.file)
      const result = await createImport(eventId, input.file, input.mode, signal)
      queryClient.setQueryData(importQuery(eventId, result.job.id).queryKey, result.job)
      return result
    },
    onSuccess: ({ job, isNew }) => {
      // 相同的檔案在發布後仍會得到先前的結果，畫面上的活動可能已經過時
      if (!isNew) refreshEvent(queryClient, eventId)
      return addToList(queryClient, eventId, job)
    },
    onError: (error) => {
      // 剛被 Admin 改變角色（A10）
      if (hasCode(error, 'forbidden')) revalidateSession(queryClient)
      refreshEvent(queryClient, eventId)
    },
    // 沒有收到回應，或其他人的匯入正在進行時，由列表得知
    onSettled: () => void refreshCursorList(queryClient, listKey),
  })
  return {
    ...mutation,
    run: (input: ImportInput, options?: Parameters<typeof mutation.mutate>[1]) => {
      // 快速連點時，按鈕還來不及停用
      if (queryClient.isMutating({ mutationKey }) === 0) mutation.mutate(input, options)
    },
  }
}

const refreshEvent = (queryClient: QueryClient, eventId: number) =>
  void queryClient.invalidateQueries({ queryKey: eventQuery(eventId).queryKey })

/** 較舊的 job 可能還沒載入，此時不加入，否則「載入更多」後會重複。 */
function addToList(queryClient: QueryClient, eventId: number, job: ImportJobSummary) {
  return updateCursorList<ImportJobSummary>(
    queryClient,
    importListKey(eventId),
    (jobs, pageIndex) =>
      pageIndex === 0 && job.id > (jobs[0]?.id ?? 0)
        ? [job, ...jobs]
        : jobs.map((item) => (item.id === job.id ? job : item)),
  )
}
