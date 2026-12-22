import {
  infiniteQueryOptions,
  queryOptions,
  useMutation,
  useQueryClient,
  type MutateOptions,
  type QueryClient,
} from '@tanstack/react-query'

import { cancelOrder, getOrder, listOrders, startPayment } from '@/api/orders'
import type { Order, OrderContent, OrderStatus } from '@/api/types'
import { clockOffset } from '@/shared/time/serverClock'

import { pollInterval, stateOf } from './orderState'

const ORDERS = ['orders'] as const
const ORDER_LISTS = [...ORDERS, 'list'] as const

/** 占用購票額度的訂單（B29）。 */
const ACTIVE_STATUSES: readonly OrderStatus[] = ['pending_payment', 'payment_processing', 'paid']

export function orderQuery(id: number) {
  return queryOptions({
    queryKey: [...ORDERS, 'detail', id],
    queryFn: ({ signal }) => getOrder(id, signal),
    refetchInterval: ({ state: { data, dataUpdatedAt } }) =>
      data !== undefined &&
      pollInterval(data, Date.now() + clockOffset(data.server_time, dataUpdatedAt)),
  })
}

/** 自己在此活動占用額度的訂單。最多 4 筆，不需翻頁。Viewer 不可使用。 */
export function activeOrdersQuery(eventId: number) {
  return queryOptions({
    queryKey: [...ORDER_LISTS, 'active', eventId],
    queryFn: ({ signal }) => listOrders({ eventId, statuses: ACTIVE_STATUSES }, signal),
    refetchInterval: ({ state: { data, dataUpdatedAt } }) =>
      data !== undefined &&
      listPollInterval(data.items, Date.now() + clockOffset(data.server_time, dataUpdatedAt)),
  })
}

export const myOrdersQuery = infiniteQueryOptions({
  queryKey: [...ORDER_LISTS, 'mine'],
  queryFn: ({ pageParam, signal }) => listOrders({ cursor: pageParam }, signal),
  initialPageParam: undefined as string | undefined,
  getNextPageParam: (page) => page.next_cursor ?? undefined,
  refetchInterval: ({ state: { data, dataUpdatedAt } }) => {
    const latest = data?.pages.at(-1)
    if (data === undefined || latest === undefined) return false
    const serverNow = Date.now() + clockOffset(latest.server_time, dataUpdatedAt)
    return listPollInterval(
      data.pages.flatMap((page) => page.items),
      serverNow,
    )
  },
})

/** 列表依最早需要更新的那一筆訂單。 */
function listPollInterval(orders: OrderContent[], serverNow: number): number | false {
  const intervals = orders
    .map((order) => pollInterval(order, serverNow))
    .filter((interval) => interval !== false)
  return intervals.length > 0 ? Math.min(...intervals) : false
}

export function refreshOrders(queryClient: QueryClient): Promise<void> {
  return queryClient.invalidateQueries({ queryKey: ORDERS })
}

function useOrderAction(action: (id: number) => Promise<Order>, id: number) {
  const queryClient = useQueryClient()
  const { queryKey } = orderQuery(id)
  // 同一筆訂單的付款與取消共用，避免同時送出
  const mutationKey = [...ORDERS, 'action', id]
  const mutation = useMutation<Order, Error, string>({
    mutationKey,
    // 變數為送出時的狀態，用於判斷失敗的說明是否仍然適用
    mutationFn: () => action(id),
    onSuccess: async (order) => {
      // 進行中的查詢可能帶有操作之前的狀態
      await queryClient.cancelQueries({ queryKey })
      queryClient.setQueryData(queryKey, order)
      void queryClient.invalidateQueries({ queryKey: ORDER_LISTS })
    },
    // 失敗或沒有收到回應時，先取得最新的狀態，再由使用者決定是否重送
    onError: () => refreshOrders(queryClient),
  })
  return {
    ...mutation,
    /** 已有操作進行中時忽略。快速連點時，按鈕還來不及停用。 */
    run: (order: Order, options?: MutateOptions<Order, Error, string>) => {
      if (queryClient.isMutating({ mutationKey }) === 0) mutation.mutate(stateOf(order), options)
    },
  }
}

export const useStartPayment = (id: number) => useOrderAction(startPayment, id)
export const useCancelOrder = (id: number) => useOrderAction(cancelOrder, id)
