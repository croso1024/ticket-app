import { queryOptions, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState, useSyncExternalStore } from 'react'

import { getSeatLayout, getSeatSnapshot, seatStreamUrl } from '@/api/seats'
import type { EventContent, SeatLayout } from '@/api/types'
import { revalidateSession } from '@/features/auth/session'
import { refreshOrders } from '@/features/orders/queries'

import { RESYNC_MAX_DELAY_MS, SeatSync, type SeatStates, type SyncStatus } from './sync/seatSync'
import { connectWebSocket } from './sync/webSocketStream'

export interface SeatName {
  zone_code: string
  row_label: string
  seat_number: number
}

export interface Seats {
  layout: SeatLayout | undefined
  layoutError: Error | null
  retryLayout: () => void
  /** 尚未取得時為 `null`。 */
  states: SeatStates | null
  status: SyncStatus
  names: ReadonlyMap<number, SeatName>
}

/** 發布後座位不再改變；草稿仍可能匯入新座位。 */
const layoutQuery = (event: EventContent) =>
  queryOptions({
    queryKey: ['seats', 'layout', event.id],
    queryFn: ({ signal }) => getSeatLayout(event.id, signal),
    staleTime: event.status === 'published' ? Infinity : 0,
  })

/** 一個活動的座位配置與即時狀態。 */
export function useSeats(event: EventContent): Seats {
  const layout = useQuery(layoutQuery(event))
  const sync = useSeatSync(event.id, layout.data !== undefined)
  const names = useMemo(
    () =>
      new Map(
        layout.data?.zones.flatMap(({ zone_code, rows }) =>
          rows.flatMap(({ row_label, seats }) =>
            seats.map(({ seat_id, seat_number }): [number, SeatName] => [
              seat_id,
              { zone_code, row_label, seat_number },
            ]),
          ),
        ),
      ),
    [layout.data],
  )
  return {
    layout: layout.data,
    layoutError: layout.data === undefined ? layout.error : null,
    retryLayout: () => void layout.refetch(),
    states: sync.seats,
    status: useSettledStatus(sync.status),
    names,
  }
}

function useSeatSync(eventId: number, isEnabled: boolean) {
  const queryClient = useQueryClient()
  const [sync] = useState(
    () =>
      new SeatSync({
        connect: (handlers) => connectWebSocket(seatStreamUrl(eventId), handlers),
        fetchSnapshot: (signal) => getSeatSnapshot(eventId, signal),
        onUnauthenticated: () => revalidateSession(queryClient),
        onReconnected: () => void refreshOrders(queryClient),
      }),
  )
  useEffect(() => {
    if (!isEnabled) return
    sync.start()
    return () => sync.stop()
  }, [sync, isEnabled])
  return useSyncExternalStore(sync.subscribe, sync.getState)
}

/** 必須長於收到 `resync` 後隨機等待的時間，否則正常的重新同步也會顯示。 */
const RESYNC_NOTICE_DELAY_MS = RESYNC_MAX_DELAY_MS + 500

/** 重新同步通常很快完成，持續一段時間才顯示，避免提示閃爍。 */
function useSettledStatus(status: SyncStatus): SyncStatus {
  const isResyncing = status === 'resyncing'
  const [isSlow, setIsSlow] = useState(false)
  if (!isResyncing && isSlow) setIsSlow(false)
  useEffect(() => {
    if (!isResyncing) return
    const timer = setTimeout(() => setIsSlow(true), RESYNC_NOTICE_DELAY_MS)
    return () => clearTimeout(timer)
  }, [isResyncing])
  return isResyncing && !isSlow ? 'live' : status
}

export interface ZoneCount {
  available: number
  held: number
  sold: number
  total: number
}

/** 各區的座位數。尚未取得狀態時為 `null`。 */
export function countSeats(
  layout: SeatLayout | undefined,
  states: SeatStates | null,
): ReadonlyMap<string, ZoneCount> | null {
  if (!layout || !states) return null
  return new Map(
    layout.zones.map(({ zone_code, rows }) => {
      const count: ZoneCount = { available: 0, held: 0, sold: 0, total: 0 }
      for (const row of rows) {
        for (const { seat_id } of row.seats) {
          count.total += 1
          const status = states.get(seat_id)?.status
          if (status) count[status] += 1
        }
      }
      return [zone_code, count]
    }),
  )
}
