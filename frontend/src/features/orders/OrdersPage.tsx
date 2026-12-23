import { useInfiniteQuery } from '@tanstack/react-query'
import { Button, Empty } from 'antd'
import { Link } from 'react-router'

import type { OrderContent } from '@/api/types'
import { ErrorNotice } from '@/shared/errors/NoticeBox'
import { PageError, PageLoading } from '@/shared/PageState'
import { StatusTag, type TagColor } from '@/shared/StatusTag'
import { formatDateTime, formatDuration, formatMoney, formatSeat } from '@/shared/format'
import { clockOffset, secondsUntil, useServerClock } from '@/shared/time/serverClock'
import ui from '@/shared/ui.module.css'

import { orderScene, type OrderScene } from './orderState'
import styles from './OrdersPage.module.css'
import { myOrdersQuery } from './queries'

const TAGS: Record<OrderScene, [color: TagColor, text: string]> = {
  pending: ['blue', '等待付款'],
  failed: ['red', '付款失敗，可再試'],
  processing: ['blue', '付款處理中'],
  confirming: ['grey', '確認中'],
  paid: ['green', '已付款'],
  paid_ended: ['green', '已付款'],
  checking: ['orange', '確認付款結果中'],
  refunding: ['orange', '退款處理中'],
  refunded: ['grey', '已退款'],
  expired: ['grey', '已逾時'],
  cancelled: ['grey', '已取消'],
}

export function OrdersPage() {
  const query = useInfiniteQuery(myOrdersQuery)
  if (query.data === undefined) {
    return query.error ? (
      <PageError error={query.error} onRetry={() => void query.refetch()} />
    ) : (
      <PageLoading />
    )
  }
  // 每筆訂單沒有 server_time，只有列表的最外層才有
  const serverTime = query.data.pages.at(-1)?.server_time
  const offset = serverTime ? clockOffset(serverTime, query.dataUpdatedAt) : 0
  const orders = query.data.pages.flatMap((page) => page.items)

  return (
    <main className={`${ui.page} ${ui.narrow}`}>
      <h1>我的訂單</h1>
      {orders.length === 0 && (
        <Empty description="還沒有訂單">
          <Link to="/events">查看活動</Link>
        </Empty>
      )}
      {orders.map((order) => (
        <OrderListItem key={order.id} order={order} offset={offset} />
      ))}
      {query.isFetchNextPageError && <ErrorNotice error={query.error} />}
      {query.hasNextPage && (
        <Button loading={query.isFetchingNextPage} onClick={() => void query.fetchNextPage()}>
          載入更多
        </Button>
      )}
    </main>
  )
}

function OrderListItem({ order, offset }: { order: OrderContent; offset: number }) {
  const scene = useServerClock(offset, (now) => orderScene(order, now))
  const [color, text] = TAGS[scene]
  return (
    <Link to={`/orders/${order.id}`} className={`${ui.card} ${styles.item}`}>
      <span className={styles.main}>
        <strong>{order.event.title}</strong>
        <span>{order.items.map(formatSeat).join('、')}</span>
        <span className={`${ui.secondary} ${ui.small}`}>
          訂單 {order.id}，{formatDateTime(order.created_at)}
        </span>
      </span>
      <span className={`${styles.side} ${ui.number}`}>
        <StatusTag color={color}>{text}</StatusTag>
        <strong>{formatMoney(order.total)}</strong>
        {(scene === 'pending' || scene === 'failed') && (
          <span className={ui.small}>
            剩餘 <HoldCountdown expiresAt={order.hold_expires_at} offset={offset} />
          </span>
        )}
      </span>
    </Link>
  )
}

export function HoldCountdown({ expiresAt, offset }: { expiresAt: string; offset: number }) {
  const seconds = useServerClock(offset, (now) => secondsUntil(expiresAt, now))
  return <span className={ui.number}>{formatDuration(seconds)}</span>
}
