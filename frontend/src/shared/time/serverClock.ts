import { useSyncExternalStore } from 'react'

/**
 * 伺服器時間與這台電腦的差距（毫秒）。使用者的時鐘可能不準，倒數以此校正（B24）。
 *
 * `receivedAt` 為收到回應時的 `Date.now()`，即 TanStack Query 的 `dataUpdatedAt`。
 */
export function clockOffset(serverTime: string, receivedAt: number): number {
  return Date.parse(serverTime) - receivedAt
}

const TICK_MS = 250
const listeners = new Set<() => void>()
let timer: ReturnType<typeof setInterval> | undefined

function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  timer ??= setInterval(() => listeners.forEach((notify) => notify()), TICK_MS)
  return () => {
    listeners.delete(listener)
    if (listeners.size === 0) {
      clearInterval(timer)
      timer = undefined
    }
  }
}

/**
 * 由目前的伺服器時間計算出一個值，只有結果改變時才重新繪製。
 *
 * 結果必須是字串、數字等基本型別，否則每次都會被視為不同。
 */
export function useServerClock<T extends string | number | boolean | null>(
  offset: number,
  compute: (serverNow: number) => T,
): T {
  return useSyncExternalStore(subscribe, () => compute(Date.now() + offset))
}

/** 距離某個時間還有幾秒，最小為 0。無條件進位，因此只有真正到達時才顯示 0。 */
export function secondsUntil(time: string, serverNow: number): number {
  return Math.max(0, Math.ceil((Date.parse(time) - serverNow) / 1000))
}
