import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'

import { ApiError } from '@/api/errors'
import type { Event, SaleStatus } from '@/api/types'
import { canBuy, useUser } from '@/features/auth/session'
import { activeOrdersQuery } from '@/features/orders/queries'
import { formatDateTime, formatMoney } from '@/shared/format'
import { PageError, PageLoading } from '@/shared/PageState'
import { clockOffset } from '@/shared/time/serverClock'
import ui from '@/shared/ui.module.css'
import { useIdParam } from '@/shared/useIdParam'

import styles from './EventPage.module.css'
import { PendingOrders } from './PendingOrders'
import { PurchasePanel } from './PurchasePanel'
import { eventQuery } from './queries'
import { useSalePhase } from './salePhase'

export function EventPage() {
  const id = useIdParam('eventId')
  if (id === null) return <PageError error={new ApiError('not_found')} />
  return <EventLoader key={id} id={id} />
}

function EventLoader({ id }: { id: number }) {
  const { data: event, dataUpdatedAt, error, refetch } = useQuery(eventQuery(id))
  if (event === undefined) {
    return error ? <PageError error={error} onRetry={() => void refetch()} /> : <PageLoading />
  }
  return <EventDetail event={event} offset={clockOffset(event.server_time, dataUpdatedAt)} />
}

function EventDetail({ event, offset }: { event: Event; offset: number }) {
  const user = useUser()
  const phase = useSalePhase(event, offset)
  // Viewer 查詢訂單會得到 forbidden
  const orders = useQuery({ ...activeOrdersQuery(event.id), enabled: canBuy(user) }).data?.items
  const [zoneCode, setZoneCode] = useState<string | null>(null)
  const zone = event.zones.find((item) => item.zone_code === zoneCode) ?? event.zones[0]

  return (
    <main className={ui.page}>
      <div className={styles.top}>
        <div>
          <h1>{event.title}</h1>
          <span className={ui.secondary}>
            {event.category}，{event.venue}
          </span>
        </div>
        <SaleState event={event} phase={phase} />
      </div>
      <div className={styles.zones}>
        {event.zones.map((item) => (
          <button
            key={item.zone_code}
            type="button"
            className={styles.zone}
            aria-pressed={item === zone}
            onClick={() => setZoneCode(item.zone_code)}
          >
            <span className={ui.between}>
              <strong>{item.zone_code} 區</strong>
              <span className={ui.number}>{formatMoney(item.price)}</span>
            </span>
          </button>
        ))}
      </div>
      <div className={styles.columns}>
        <div className={styles.content}>
          {event.description && (
            <section className={`${ui.card} ${styles.description}`}>{event.description}</section>
          )}
        </div>
        <aside className={styles.aside}>
          <PendingOrders orders={orders ?? []} offset={offset} />
          {zone && (
            <PurchasePanel event={event} phase={phase} offset={offset} zone={zone} orders={orders} />
          )}
        </aside>
      </div>
    </main>
  )
}

const PHASE_NAMES: Record<SaleStatus, string> = {
  not_published: '草稿',
  not_started: '尚未開賣',
  on_sale: '販售中',
  ended: '售票結束',
}

function SaleState({ event, phase }: { event: Event; phase: SaleStatus }) {
  const time =
    phase === 'not_started' || phase === 'not_published'
      ? `${formatDateTime(event.sale_starts_at)} 開賣`
      : `${formatDateTime(event.sale_ends_at)} ${phase === 'ended' ? '結束' : '結束售票'}`
  return (
    <div className={styles.state}>
      <span className={`${styles.badge} ${phase === 'on_sale' ? styles.onSale : ''}`}>
        {PHASE_NAMES[phase]}
      </span>
      <span className={`${ui.secondary} ${ui.number}`}>{time}</span>
    </div>
  )
}
