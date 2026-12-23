import { useQuery } from '@tanstack/react-query'
import { App, Button } from 'antd'
import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router'

import { ApiError, hasCode } from '@/api/errors'
import type { SeatSelection } from '@/api/orders'
import type { Event, SaleStatus } from '@/api/types'
import { canBuy, canExportReports, canManageEvent, isAdmin, useUser } from '@/features/auth/session'
import { activeOrdersQuery } from '@/features/orders/queries'
import { useOrderPlacement } from '@/features/orders/useOrderPlacement'
import { ownSeats } from '@/features/seats/seatLook'
import type { SyncStatus } from '@/features/seats/sync/seatSync'
import { countSeats, useSeats, type ZoneCount } from '@/features/seats/useSeats'
import { formatDateTime, MAX_SEATS } from '@/shared/format'
import { PageError, PageLoading } from '@/shared/PageState'
import { clockOffset } from '@/shared/time/serverClock'
import ui from '@/shared/ui.module.css'
import { useIdParam } from '@/shared/useIdParam'

import { EndSaleButton } from './EndSaleButton'
import styles from './EventPage.module.css'
import { PendingOrders } from './PendingOrders'
import { PurchasePanel, quotaOf, type PurchaseMode } from './PurchasePanel'
import { eventQuery } from './queries'
import { SaleBadge } from './SaleBadge'
import { useSalePhase } from './salePhase'
import { SeatSection } from './SeatSection'
import { useSeatPicks } from './useSeatPicks'
import { ZoneCards } from './ZoneCards'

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
  const navigate = useNavigate()
  const { message } = App.useApp()
  const isBuyer = canBuy(user)
  const phase = useSalePhase(event, offset)
  const seats = useSeats(event)
  // Viewer 查詢訂單會得到 forbidden
  const orders = useQuery({ ...activeOrdersQuery(event.id), enabled: isBuyer }).data?.items
  const placement = useOrderPlacement(event.id)

  const [zoneCode, setZoneCode] = useState<string | null>(null)
  const [preferredMode, setMode] = useState<PurchaseMode>('pick')
  const zone = event.zones.find((item) => item.zone_code === zoneCode) ?? event.zones[0]
  // 沒有座位圖時仍可由系統配位
  const mode = seats.layoutError ? 'auto' : preferredMode

  const own = useMemo(() => ownSeats(orders ?? []), [orders])
  const { room } = quotaOf(orders)
  const picks = useSeatPicks({
    states: seats.states,
    own,
    room,
    isOrdering: placement.isPending,
    isUnresolved: placement.isUnresolved,
  })
  const counts = useMemo(() => countSeats(seats.layout, seats.states), [seats.layout, seats.states])
  const total = useMemo(() => counts && sumCounts([...counts.values()]), [counts])
  // API 沒有「已售完」的狀態，由座位狀態判斷（U11）。斷線時的狀態可能已過期，不可因此阻擋下單（B28）
  const soldOut =
    total && total.total > 0 && total.available === 0 && seats.status !== 'reconnecting'
      ? total
      : null

  const order = (selection: SeatSelection) =>
    placement.mutate(selection, {
      onSuccess: ({ id }) => void navigate(`/orders/${id}`),
      onError: (error) => {
        if (hasCode(error, 'seats_unavailable') && Array.isArray(error.details.seat_ids)) {
          picks.markLost(error.details.seat_ids as number[])
        }
      },
    })
  const select = (seatId: number) => {
    if (!picks.toggle(seatId)) {
      void message.info(`每人最多 ${MAX_SEATS} 張，無法再選取座位`)
    } else if (placement.error && !placement.isUnresolved) {
      placement.reset()
    }
  }
  const canSelect = isBuyer && phase === 'on_sale' && mode === 'pick' && !placement.isPending

  return (
    <main className={ui.page}>
      <div className={styles.top}>
        <div>
          <h1>{event.title}</h1>
          <span className={ui.secondary}>
            {event.category}，{event.venue}
          </span>
        </div>
        <div className={styles.state}>
          <SaleState event={event} phase={phase} soldOut={soldOut} />
          {!seats.layoutError && <ConnectionState status={seats.status} />}
          {canExportReports(user, event) && (
            <div className={styles.actions}>
              {canManageEvent(user, event) && (
                <Button onClick={() => void navigate(`/events/${event.id}/manage`)}>管理活動</Button>
              )}
              <Button onClick={() => void navigate(`/events/${event.id}/reports`)}>報表</Button>
              {isAdmin(user) && <EndSaleButton event={event} phase={phase} />}
            </div>
          )}
        </div>
      </div>
      <ZoneCards zones={event.zones} selected={zone} counts={counts} onSelect={setZoneCode} />
      <div className={styles.columns}>
        <div className={styles.content}>
          {zone && (
            <SeatSection
              zone={zone}
              seats={seats}
              own={own}
              picked={picks.picked}
              lost={picks.lost}
              isBuyer={isBuyer}
              onSelect={canSelect ? select : undefined}
            />
          )}
          {event.description && (
            <section className={`${ui.card} ${styles.description}`}>{event.description}</section>
          )}
        </div>
        <aside className={styles.aside}>
          <PendingOrders orders={orders ?? []} offset={offset} />
          {zone && (
            <PurchasePanel
              event={event}
              phase={phase}
              offset={offset}
              zone={zone}
              orders={orders}
              mode={mode}
              onModeChange={setMode}
              soldOut={soldOut}
              seatNames={seats.names}
              picks={picks}
              placement={placement}
              onOrder={order}
            />
          )}
        </aside>
      </div>
    </main>
  )
}

function sumCounts(counts: ZoneCount[]): ZoneCount {
  const sum = (key: keyof ZoneCount) => counts.reduce((total, count) => total + count[key], 0)
  return { available: sum('available'), held: sum('held'), sold: sum('sold'), total: sum('total') }
}

interface SaleStateProps {
  event: Event
  phase: SaleStatus
  soldOut: ZoneCount | null
}

function SaleState({ event, phase, soldOut }: SaleStateProps) {
  const time =
    phase === 'not_started' || phase === 'not_published'
      ? `${formatDateTime(event.sale_starts_at)} 開賣`
      : `${formatDateTime(event.sale_ends_at)} ${phase === 'ended' ? '結束' : '結束售票'}`
  return (
    <>
      <SaleBadge
        state={phase !== 'on_sale' || !soldOut ? phase : soldOut.held > 0 ? 'unavailable' : 'sold_out'}
      />
      <span className={`${ui.secondary} ${ui.number}`}>{time}</span>
    </>
  )
}

const CONNECTION_NAMES: Record<SyncStatus, string> = {
  connecting: '連線中',
  live: '即時更新中',
  delayed: '座位狀態可能延遲',
  resyncing: '重新同步中',
  reconnecting: '重新連線中',
  not_found: '無法取得座位狀態',
}

function ConnectionState({ status }: { status: SyncStatus }) {
  return (
    <span className={`${styles.connection} ${status === 'live' ? styles.live : ''}`}>
      {CONNECTION_NAMES[status]}
    </span>
  )
}
