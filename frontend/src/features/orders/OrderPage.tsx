import { useQuery } from '@tanstack/react-query'
import { Link, useLocation } from 'react-router'

import { ApiError } from '@/api/errors'
import type { Order } from '@/api/types'
import { useUser } from '@/features/auth/session'
import { PageError, PageLoading } from '@/shared/PageState'
import { formatDateTime, formatMoney, formatSeat } from '@/shared/format'
import { clockOffset } from '@/shared/time/serverClock'
import ui from '@/shared/ui.module.css'
import { useIdParam } from '@/shared/useIdParam'

import styles from './OrderPage.module.css'
import { OrderPanel } from './OrderPanel'
import { orderQuery } from './queries'

/** 由訂單管理開啟訂單時，以路由的 state 記住當時的篩選，供返回使用。 */
export const openedFromAdminOrders = (search: string) => ({ adminOrdersSearch: search })

function AdminOrdersLink() {
  const state = useLocation().state as { adminOrdersSearch?: unknown } | null
  const search = state?.adminOrdersSearch
  return (
    <Link
      to={{ pathname: '/admin/orders', search: typeof search === 'string' ? search : '' }}
      className={styles.back}
    >
      返回訂單管理
    </Link>
  )
}

export function OrderPage() {
  const id = useIdParam('orderId')
  if (id === null) return <PageError error={new ApiError('not_found')} />
  // 換到另一筆訂單時重置操作中的狀態
  return <OrderDetail key={id} id={id} />
}

function OrderDetail({ id }: { id: number }) {
  const user = useUser()
  const { data: order, dataUpdatedAt, error, refetch } = useQuery(orderQuery(id))
  if (order === undefined) {
    return error ? <PageError error={error} onRetry={() => void refetch()} /> : <PageLoading />
  }
  const isOwn = order.user.id === user.id
  return (
    <main className={`${ui.page} ${ui.narrow}`}>
      <div>
        {!isOwn && <AdminOrdersLink />}
        <h1>{order.event.title}</h1>
        <span className={ui.secondary}>
          訂單 {order.id}，建立於 {formatDateTime(order.created_at)}
          {!isOwn && `，購買人 ${order.user.email}`}
        </span>
      </div>
      <div className={styles.columns}>
        <OrderPanel order={order} offset={clockOffset(order.server_time, dataUpdatedAt)} />
        <OrderItems order={order} />
      </div>
    </main>
  )
}

function OrderItems({ order }: { order: Order }) {
  return (
    <section className={`${ui.card} ${styles.details}`}>
      <h2>座位與金額</h2>
      <table className={`${styles.table} ${ui.number}`}>
        <thead className={ui.secondary}>
          <tr>
            <th scope="col">座位</th>
            <th scope="col">票價</th>
          </tr>
        </thead>
        <tbody>
          {order.items.map((item) => (
            <tr key={item.seat_id}>
              <th scope="row">{formatSeat(item)}</th>
              <td>{formatMoney(item.price)}</td>
            </tr>
          ))}
        </tbody>
        <tfoot>
          <tr>
            <th scope="row">票價小計</th>
            <td>{formatMoney(order.subtotal)}</td>
          </tr>
          <tr>
            <th scope="row">服務費 5%</th>
            <td>{formatMoney(order.service_fee)}</td>
          </tr>
          <tr className={styles.total}>
            <th scope="row">總計</th>
            <td>{formatMoney(order.total)}</td>
          </tr>
        </tfoot>
      </table>
    </section>
  )
}
