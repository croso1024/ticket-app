import type { OrderContent, OrderStatus } from '@/api/types'
import type { TagColor } from '@/shared/StatusTag'

/** 依訂單進行的順序，也是篩選選項的順序。 */
export const ORDER_STATUSES: readonly OrderStatus[] = [
  'pending_payment',
  'payment_processing',
  'paid',
  'expired',
  'cancelled',
]

export const ORDER_STATUS_TAGS: Record<OrderStatus, [color: TagColor, text: string]> = {
  pending_payment: ['blue', '等待付款'],
  payment_processing: ['blue', '付款處理中'],
  paid: ['green', '已付款'],
  expired: ['grey', '已逾時'],
  cancelled: ['grey', '已取消'],
}

/** 訂單的狀態無法表示的付款情況（U27）。沒有時為 `null`。 */
export function paymentNote({ status, payment }: Pick<OrderContent, 'status' | 'payment'>): string | null {
  if (status === 'pending_payment') return payment?.status === 'failed' ? '前次付款失敗' : null
  if (status !== 'expired' && status !== 'cancelled') return null
  switch (payment?.status) {
    case 'processing':
      return '正在確認付款結果'
    case 'refund_pending':
      return '退款處理中'
    case 'refunded':
      return '已全額退款'
    default:
      return null
  }
}
