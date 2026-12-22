import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'

import { hasCode } from '@/api/errors'
import { createOrder, type SeatSelection } from '@/api/orders'
import { eventQuery } from '@/features/events/queries'

import { createIdempotencyKey, isUncertain, OrderPlacer } from './orderPlacer'
import { activeOrdersQuery, refreshOrders } from './queries'

const wait = (milliseconds: number) => new Promise<void>((done) => setTimeout(done, milliseconds))

export type OrderPlacement = ReturnType<typeof useOrderPlacement>

/** 在一個活動下單。idempotency key 的規則見 `OrderPlacer`。 */
export function useOrderPlacement(eventId: number) {
  const queryClient = useQueryClient()
  const [isConfirming, setIsConfirming] = useState(false)
  const [placer] = useState(
    () =>
      new OrderPlacer({
        send: createOrder,
        fetchOrderIds: async () => {
          const query = { ...activeOrdersQuery(eventId), staleTime: 0 }
          return (await queryClient.fetchQuery(query)).items.map((order) => order.id)
        },
        wait,
        createKey: createIdempotencyKey,
      }),
  )

  const mutation = useMutation({
    mutationFn: (selection: SeatSelection) => {
      const known = queryClient.getQueryData(activeOrdersQuery(eventId).queryKey)
      return placer.place(
        { event_id: eventId, ...selection },
        known?.items.map((order) => order.id) ?? null,
        () => setIsConfirming(true),
      )
    },
    // 不使用回應更新快取：重送時回傳的是當時保存的內容，狀態可能已經改變。訂單頁會重新取得
    onSuccess: () => void refreshOrders(queryClient),
    onError: (error) => {
      if (hasCode(error, 'sale_not_open', 'not_found')) {
        void queryClient.invalidateQueries({ queryKey: eventQuery(eventId).queryKey })
      }
      // 系統錯誤時訂單可能已經建立
      if (isUncertain(error) || hasCode(error, 'purchase_limit_exceeded')) {
        void refreshOrders(queryClient)
      }
    },
    onSettled: () => setIsConfirming(false),
  })
  return {
    ...mutation,
    /** 沒有收到明確的結果，正在自動確認。 */
    isConfirming,
    /** 進行中，或失敗但無法得知訂單是否已經建立。 */
    isUnresolved: mutation.isPending || (mutation.error !== null && isUncertain(mutation.error)),
  }
}
