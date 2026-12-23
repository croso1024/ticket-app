import type { MetricPoint } from '@/api/types'

/** 正常時最新的資料約在 2～4 秒前（docs/API.md「監控指標」），超過此值視為中斷。 */
export const STALE_AFTER_SECONDS = 10
/** 開始有資料後的這段時間，數值還不足以判斷趨勢。 */
const WARM_UP_SECONDS = 60
/** 較短的空白屬於正常的寫入延遲。 */
const MIN_GAP_SECONDS = 5

/** 只有這個欄位能分辨「沒有資料」與「沒有流量」，後者為 0。 */
const hasData = (point: MetricPoint) => point.rps !== null

/** 最新一筆資料的位置，沒有任何資料時為 -1。 */
export const latestIndex = (points: readonly MetricPoint[]) => points.findLastIndex(hasData)

/** 最新一筆資料是幾秒前。沒有任何資料時為 null。 */
export function dataAge(points: readonly MetricPoint[], now: number): number | null {
  const latest = points[latestIndex(points)]
  return latest ? Math.max(0, Math.floor((now - Date.parse(latest.at)) / 1000)) : null
}

/**
 * 將區間往後移動到現在，空出的部分為沒有資料。
 *
 * 無法連線到 API 時得不到新的區間，否則畫面會停在中斷前的樣子，看不出已經過了多久。
 */
export function extendToNow(points: MetricPoint[], age: number): MetricPoint[] {
  const last = points.at(-1)
  const missing = Math.min(age - (points.length - 1 - latestIndex(points)), points.length)
  if (last === undefined || missing <= 0) return points
  const added = Array.from({ length: missing }, (_, i) => ({
    at: new Date(Date.parse(last.at) + (i + 1) * 1000).toISOString(),
    rps: null,
    error_rate: null,
    latency_ms: null,
    connections: null,
    purchase_failure_rate: null,
  }))
  return [...points.slice(missing), ...added]
}

export function isWarmingUp(points: readonly MetricPoint[]): boolean {
  const first = points.findIndex(hasData)
  return first > 0 && points.length - first < WARM_UP_SECONDS
}

export interface Gap {
  from: number
  to: number
  /** leading 為開始收集之前，trailing 為持續到現在的中斷。 */
  kind: 'leading' | 'middle' | 'trailing'
}

/** 沒有資料的區段，包含頭尾。全部都沒有資料時為 trailing。 */
export function findGaps(points: readonly MetricPoint[]): Gap[] {
  const gaps: Gap[] = []
  let from = 0
  for (let i = 0; i <= points.length; i++) {
    const point = points[i]
    if (point && !hasData(point)) continue
    if (i - from >= MIN_GAP_SECONDS) {
      gaps.push({ from, to: i - 1, kind: !point ? 'trailing' : from === 0 ? 'leading' : 'middle' })
    }
    from = i + 1
  }
  return gaps
}
