import type { OrderContent } from '@/api/types'

/** 訂單頁的各種畫面，對應設計稿的「訂單的各種狀態」。 */
export type OrderScene =
  | 'pending' // 等待付款
  | 'failed' // 付款失敗，可再試一次
  | 'processing' // 付款處理中
  | 'confirming' // 倒數歸零，等待後端回覆
  | 'paid'
  | 'paid_ended' // 已付款，但售票已結束
  | 'checking' // 訂單已結束，付款結果仍在確認
  | 'refunding'
  | 'refunded'
  | 'expired'
  | 'cancelled'

type OrderFacts = Pick<OrderContent, 'status' | 'payment' | 'hold_expires_at' | 'event'>

/** 仍在占用鎖位期限的訂單。 */
export function isHolding(order: Pick<OrderContent, 'status'>): boolean {
  return order.status === 'pending_payment' || order.status === 'payment_processing'
}

function isHoldOver(order: OrderFacts, serverNow: number): boolean {
  return isHolding(order) && serverNow >= Date.parse(order.hold_expires_at)
}

export function orderScene(order: OrderFacts, serverNow: number): OrderScene {
  // 是否逾時由後端判斷，前端只顯示確認中（B24）
  if (isHoldOver(order, serverNow)) return 'confirming'
  switch (order.status) {
    case 'pending_payment':
      return order.payment?.status === 'failed' ? 'failed' : 'pending'
    case 'payment_processing':
      return 'processing'
    case 'paid':
      return serverNow < Date.parse(order.event.sale_ends_at) ? 'paid' : 'paid_ended'
    case 'expired':
    case 'cancelled':
      switch (order.payment?.status) {
        case 'processing':
          return 'checking'
        case 'refund_pending':
          return 'refunding'
        case 'refunded':
          return 'refunded'
        default:
          return order.status
      }
  }
}

/** 訂單與付款的狀態，用於判斷訂單是否已經改變。 */
export function stateOf({ status, payment }: Pick<OrderContent, 'status' | 'payment'>): string {
  return [status, payment?.id, payment?.status].join()
}

/** 鎖位時間可調整，限制在 setInterval 的上限（約 24 天）之內。 */
const MAX_INTERVAL_MS = 86_400_000

/**
 * 多久後重新取得訂單（B26）。`false` 代表不需要。
 *
 * 等待付款的訂單在期限到達時重新取得（B24）。必須由這裡安排，不可依賴畫面重新繪製後再計算。
 */
export function pollInterval(order: OrderFacts, serverNow: number): number | false {
  if (order.status === 'payment_processing' || isHoldOver(order, serverNow)) return 1000
  if (order.status === 'pending_payment') {
    return Math.min(Date.parse(order.hold_expires_at) - serverNow, MAX_INTERVAL_MS)
  }
  const isEnded = order.status === 'expired' || order.status === 'cancelled'
  const isSettling =
    order.payment?.status === 'processing' || order.payment?.status === 'refund_pending'
  return isEnded && isSettling ? 5000 : false
}
