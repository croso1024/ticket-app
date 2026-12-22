import {
  infiniteQueryOptions,
  keepPreviousData,
  queryOptions,
  useMutation,
  useQueryClient,
} from '@tanstack/react-query'

import { endSale, getEvent, listEvents, type EventFilter } from '@/api/events'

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

export function useEndSale(id: number) {
  const queryClient = useQueryClient()
  const { queryKey } = eventQuery(id)
  return useMutation({
    mutationFn: () => endSale(id),
    onSuccess: async (event) => {
      await queryClient.cancelQueries({ queryKey })
      queryClient.setQueryData(queryKey, event)
      void queryClient.invalidateQueries({ queryKey: EVENT_LISTS })
    },
    // 沒有收到回應時可能已經結束，由最新的狀態判斷
    onError: () => queryClient.invalidateQueries({ queryKey }),
  })
}
