import type { OrderContent, SeatState } from '@/api/types'

/** 座位在圖上的樣式。 */
export type SeatLook =
  | 'available'
  | 'selected'
  | 'held'
  | 'sold'
  | 'mine_held'
  | 'mine_paid'
  | 'unknown' // 尚未取得狀態

export const LOOK_NAMES: Record<SeatLook, string> = {
  available: '可購買',
  selected: '已選取',
  held: '鎖定中',
  sold: '已售出',
  mine_held: '你鎖定的',
  mine_paid: '你已購買',
  unknown: '尚未取得狀態',
}

export type OwnSeats = ReadonlyMap<number, 'mine_held' | 'mine_paid'>

/** 座位圖不含使用者資訊，由自己的訂單得知哪些座位屬於自己（R4）。 */
export function ownSeats(orders: readonly OrderContent[]): OwnSeats {
  return new Map(
    orders.flatMap((order) =>
      order.items.map((item) => [item.seat_id, order.status === 'paid' ? 'mine_paid' : 'mine_held']),
    ),
  )
}

export function seatLook(
  seatId: number,
  seats: ReadonlyMap<number, SeatState> | null,
  own: OwnSeats,
  selected: ReadonlySet<number>,
): SeatLook {
  if (selected.has(seatId)) return 'selected'
  return own.get(seatId) ?? seats?.get(seatId)?.status ?? 'unknown'
}
