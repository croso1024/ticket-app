import { Link } from 'react-router'

import type { OrderContent } from '@/api/types'
import { isHolding } from '@/features/orders/orderState'
import { HoldCountdown } from '@/features/orders/OrdersPage'
import ui from '@/shared/ui.module.css'

import styles from './PurchasePanel.module.css'

/**
 * 尚未完成付款的訂單。售完或售票結束後仍要顯示，因為期限內仍可付款（B13、U3）。
 *
 * 同一活動可有多筆（B12），此時顯示最早的期限並前往訂單列表。
 */
export function PendingOrders({ orders, offset }: { orders: OrderContent[]; offset: number }) {
  const pending = orders
    .filter(isHolding)
    .sort((a, b) => Date.parse(a.hold_expires_at) - Date.parse(b.hold_expires_at))
  const [earliest] = pending
  if (earliest === undefined) return null
  return (
    <div className={`${ui.card} ${ui.between} ${styles.pending}`}>
      <div>
        <strong>{pending.length} 筆訂單等待付款</strong>
        <div className={`${ui.secondary} ${ui.small}`}>
          {pending.length > 1 && '最早的'}剩餘{' '}
          <HoldCountdown expiresAt={earliest.hold_expires_at} offset={offset} />
          ，逾時會釋出座位
        </div>
      </div>
      <Link to={pending.length > 1 ? '/orders' : `/orders/${earliest.id}`}>前往付款</Link>
    </div>
  )
}
