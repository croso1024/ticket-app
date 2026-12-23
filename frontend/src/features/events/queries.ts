import {
  infiniteQueryOptions,
  keepPreviousData,
  queryOptions,
  useIsMutating,
  useMutation,
  useQueryClient,
  type MutateOptions,
  type QueryClient,
} from '@tanstack/react-query'

import {
  createEvent,
  deleteEvent,
  endSale,
  getEvent,
  listEvents,
  publishEvent,
  updateEvent,
  type EventChanges,
  type EventFilter,
} from '@/api/events'
import { hasCode } from '@/api/errors'
import type { Event } from '@/api/types'
import { revalidateSession } from '@/features/auth/session'
import { importListKey, importsKey } from '@/features/imports/keys'
import { layoutKey } from '@/features/seats/queries'

const EVENT_LISTS = ['events', 'list'] as const

export const eventQuery = (id: number) =>
  queryOptions({
    queryKey: ['events', 'detail', id],
    queryFn: ({ signal }) => getEvent(id, signal),
  })

/** 換頁時篩選與排序必須與第一頁相同，因此都是 key 的一部分，改變後由第一頁重新開始。 */
export const eventListQuery = (filter: EventFilter) =>
  infiniteQueryOptions({
    queryKey: [...EVENT_LISTS, filter],
    queryFn: ({ pageParam, signal }) => listEvents(filter, pageParam, signal),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    // 改變篩選時先保留原本的結果，避免畫面閃爍
    placeholderData: keepPreviousData,
  })

/** 以操作的回應更新快取。 */
async function storeEvent(queryClient: QueryClient, event: Event): Promise<void> {
  const { queryKey } = eventQuery(event.id)
  // 進行中的查詢可能帶有操作之前的內容
  await queryClient.cancelQueries({ queryKey })
  queryClient.setQueryData(queryKey, event)
  void queryClient.invalidateQueries({ queryKey: EVENT_LISTS })
}

export function useEndSale(id: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => endSale(id),
    onSuccess: (event) => storeEvent(queryClient, event),
    // 沒有收到回應時可能已經結束，由最新的狀態判斷
    onError: () => queryClient.invalidateQueries({ queryKey: eventQuery(id).queryKey }),
  })
}

/** 由使用者要求查看最新版本，不使用快取（U19）。 */
export function useLoadLatest(id: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => queryClient.fetchQuery({ ...eventQuery(id), staleTime: 0 }),
  })
}

/**
 * 活動的管理操作。`run` 在已有相同對象的操作進行中時忽略：快速連點時，按鈕還來不及停用。
 *
 * `isPending` 也包含離開頁面之前送出的操作，否則回來後按下按鈕沒有任何反應。
 */
function useManageAction<Result, Input>(
  target: number | 'new',
  action: (input: Input) => Promise<Result>,
  callbacks: {
    onSuccess: (result: Result) => Promise<void>
    onError?: (error: Error) => Promise<unknown> | undefined
  },
) {
  const queryClient = useQueryClient()
  const mutationKey = ['events', 'manage', target]
  const mutation = useMutation<Result, Error, Input>({
    mutationKey,
    mutationFn: action,
    onSuccess: callbacks.onSuccess,
    onError: async (error) => {
      // 剛被 Admin 改變角色（A10）
      if (hasCode(error, 'forbidden')) revalidateSession(queryClient)
      // 可能是其他人開始的匯入，畫面還不知道
      if (hasCode(error, 'import_in_progress') && target !== 'new') {
        void queryClient.invalidateQueries({ queryKey: importListKey(target) })
      }
      await callbacks.onError?.(error)
    },
  })
  return {
    ...mutation,
    isPending: useIsMutating({ mutationKey }) > 0,
    run: (input: Input, options?: MutateOptions<Result, Error, Input>) => {
      if (queryClient.isMutating({ mutationKey }) === 0) mutation.mutate(input, options)
    },
  }
}

export function useCreateEvent() {
  const queryClient = useQueryClient()
  return useManageAction('new', createEvent, {
    onSuccess: (event) => storeEvent(queryClient, event),
    // 沒有收到回應時可能已經建立
    onError: async () => void queryClient.invalidateQueries({ queryKey: EVENT_LISTS }),
  })
}

export function useUpdateEvent(id: number) {
  const queryClient = useQueryClient()
  return useManageAction(id, (changes: EventChanges) => updateEvent(id, changes), {
    onSuccess: (event) => storeEvent(queryClient, event),
    onError: async (error) => {
      const latest = queryClient.invalidateQueries({ queryKey: eventQuery(id).queryKey })
      // 必須立即換成發布的區域與時間，因此等待取得後才結束（U19）
      if (hasCode(error, 'event_already_published')) await latest
    },
  })
}

export function usePublishEvent(id: number) {
  const queryClient = useQueryClient()
  return useManageAction(id, (version: number) => publishEvent(id, version), {
    onSuccess: (event) => storeEvent(queryClient, event),
    // 沒有收到回應時可能已經發布
    onError: async () => void queryClient.invalidateQueries({ queryKey: eventQuery(id).queryKey }),
  })
}

/** 成功後必須離開頁面，並以 `forgetEvent` 清除快取。 */
export function useDeleteEvent(id: number) {
  const queryClient = useQueryClient()
  const remove = async () => {
    try {
      await deleteEvent(id)
    } catch (error) {
      // 前一次已經刪除，但沒有收到回應（E17）
      if (!hasCode(error, 'not_found')) throw error
    }
  }
  return useManageAction(id, remove, {
    // 刪除進行中就離開時不會執行 `forgetEvent`，此時可能已經顯示列表
    onSuccess: async () => void queryClient.invalidateQueries({ queryKey: EVENT_LISTS }),
  })
}

/** 清除已刪除的活動。必須在離開使用這些資料的頁面之後呼叫，否則會立即重新查詢。 */
export function forgetEvent(queryClient: QueryClient, id: number): void {
  // 重新取得之前，不可先顯示包含這場活動的列表
  queryClient.removeQueries({ queryKey: EVENT_LISTS })
  queryClient.removeQueries({ queryKey: eventQuery(id).queryKey })
  queryClient.removeQueries({ queryKey: layoutKey(id) })
  queryClient.removeQueries({ queryKey: importsKey(id) })
}
