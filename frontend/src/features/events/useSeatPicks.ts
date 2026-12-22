import { useState } from 'react'

import type { OwnSeats } from '@/features/seats/seatLook'
import type { SeatStates } from '@/features/seats/sync/seatSync'

interface SeatPicksOptions {
  states: SeatStates | null
  own: OwnSeats
  /** 還可以選幾個座位。 */
  room: number
  /** 下單的請求進行中，此時不可改選。 */
  isOrdering: boolean
  /** 下單的結果尚未確定。自己的鎖定也會讓座位變成鎖定中，無法與其他人的區分（U2）。 */
  isUnresolved: boolean
}

const NONE: readonly number[] = []

/** 使用者在座位圖上點選的座位。只是暫時的標記，送出訂單前不會鎖定。 */
export function useSeatPicks({ states, own, room, isOrdering, isUnresolved }: SeatPicksOptions) {
  const [picked, setPicked] = useState(NONE)
  const [lost, setLost] = useState(NONE)

  // 選取的座位被其他人鎖定時立即取消選取（U2）。取消後即使座位釋出，也不會自動選回
  const unavailable = isUnresolved
    ? NONE
    : picked.filter((id) => own.has(id) || states?.get(id)?.status !== 'available')
  if (unavailable.length > 0) {
    setPicked(picked.filter((id) => !unavailable.includes(id)))
    setLost(unavailable.filter((id) => !own.has(id)))
  }

  return {
    picked,
    /** 下單時後端回覆無法鎖定的座位。即時事件可能稍後才送達，因此直接取消選取。 */
    markLost: (ids: readonly number[]) => {
      setPicked((current) => current.filter((id) => !ids.includes(id)))
      setLost(ids)
    },
    /** 最近一次被其他人鎖定的座位。使用者再次點選後清除。 */
    lost,
    /** 選取或取消選取。已達上限時回傳 `false`。 */
    toggle: (id: number): boolean => {
      if (isOrdering) return true
      const isPicked = picked.includes(id)
      if (!isPicked) {
        if (own.has(id) || states?.get(id)?.status !== 'available') return true
        if (picked.length >= room) return false
      }
      setLost(NONE)
      setPicked(isPicked ? picked.filter((item) => item !== id) : [...picked, id])
      return true
    },
  }
}

export type SeatPicks = ReturnType<typeof useSeatPicks>
