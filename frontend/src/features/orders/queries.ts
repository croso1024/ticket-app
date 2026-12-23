import {
  infiniteQueryOptions,
  keepPreviousData,
  queryOptions,
  useMutation,
  useQuery,
  useQueryClient,
  type MutateOptions,
  type QueryClient,
} from '@tanstack/react-query'

import { ApiError } from '@/api/errors'
import {
  cancelOrder,
  getOrder,
  listAllOrders,
  listOrders,
  startPayment,
  type AllOrdersFilter,
} from '@/api/orders'
import type { Order, OrderContent, OrderStatus } from '@/api/types'
import { clockOffset } from '@/shared/time/serverClock'

import { pollInterval } from './orderState'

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

/**
 * 所有人的訂單。不定時更新：搶票期間隨時都有處理中的訂單，會不斷重新載入，點選時列表也會移動。
 * 開啟頁面、改變篩選與取消訂單後才重新取得。
 */
export const allOrdersQuery = (filter: AllOrdersFilter) =>
  infiniteQueryOptions({
    queryKey: [...ORDER_LISTS, 'all', filter],
    queryFn: ({ pageParam, signal }) => listAllOrders(filter, pageParam, signal),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    placeholderData: keepPreviousData,
    // 每次都會重新取得已載入的所有頁，因此只有一頁時才隨切回分頁更新
    refetchOnWindowFocus: ({ state }) => (state.data?.pages.length ?? 0) <= 1,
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

export function useRefreshOrder(id: number): () => void {
  const queryClient = useQueryClient()
  return () => void queryClient.invalidateQueries({ queryKey: orderQuery(id).queryKey })
}

/** 目前頁面已取得的訂單，不送出請求。 */
export const useLoadedOrder = (id: number | null) =>
  useQuery({ ...orderQuery(id ?? 0), enabled: false }).data

function useOrderAction(action: (id: number, shown: Order) => Promise<Order>, id: number) {
  const queryClient = useQueryClient()
  const { queryKey } = orderQuery(id)
  // 同一筆訂單的付款與取消共用，避免同時送出
  const mutationKey = [...ORDERS, 'action', id]
  const mutation = useMutation<Order, Error, Order>({
    mutationKey,
    // 變數為送出時畫面上的訂單，用於判斷失敗的說明是否仍然適用
    mutationFn: (shown) => action(id, shown),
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
    run: (order: Order, options?: MutateOptions<Order, Error, Order>) => {
      if (queryClient.isMutating({ mutationKey }) === 0) mutation.mutate(order, options)
    },
  }
}

/** 確認期間購買人已完成付款。由前端產生的 code。 */
export const PAYMENT_COMPLETED = 'payment_completed'

/**
 * 代為取消。確認期間購買人可能已經付款，後端對 Admin 不會拒絕，而是直接退款，
 * 因此先取得最新的狀態，與確認時不同就不送出。
 */
async function cancelForBuyer(id: number, shown: Order): Promise<Order> {
  const latest = await getOrder(id)
  if (latest.status === shown.status) return cancelOrder(id)
  switch (latest.status) {
    case 'cancelled':
      return latest
    case 'paid':
      throw new ApiError(PAYMENT_COMPLETED)
    case 'expired':
      throw new ApiError('order_expired')
    default:
      throw new ApiError('payment_in_progress')
  }
}

export const useStartPayment = (id: number) => useOrderAction(startPayment, id)
export const useCancelOrder = (id: number, isOwn: boolean) =>
  useOrderAction(isOwn ? cancelOrder : cancelForBuyer, id)
