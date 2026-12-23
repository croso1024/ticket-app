import type { AlertRule, MetricList, MetricPoint } from '@/api/types'
import { formatNumber, formatPercent } from '@/shared/format'

export interface ChartLine {
  /** 只有一條線時不需要名稱。 */
  name?: string
  color: string
  read: (point: MetricPoint) => number | null
}

export interface ChartSpec {
  title: string
  description: string
  isWide?: boolean
  lines: ChartLine[]
  format: (value: number) => string
  /** 座標軸的刻度，預設與數值相同。 */
  formatTick?: (value: number) => string
  /** 縱軸的上限不會超過此值。 */
  ceiling?: number
  limit?: { name?: string; read: (thresholds: MetricList['thresholds']) => number }
  /** 此規則告警時加上紅框。 */
  rule?: AlertRule
}

const BLUE = '#2E6FDB'

export const CHARTS: ChartSpec[] = [
  {
    title: '購票失敗率',
    description: '全站，下單時座位已被搶走的比例',
    lines: [{ color: BLUE, read: (point) => point.purchase_failure_rate }],
    format: formatPercent,
    ceiling: 1,
    limit: { read: (thresholds) => thresholds.purchase_failure_rate },
    rule: 'purchase_failure_rate',
  },
  {
    title: '系統錯誤率',
    description: '只計算系統錯誤',
    lines: [{ color: BLUE, read: (point) => point.error_rate }],
    format: formatPercent,
    ceiling: 1,
    limit: { read: (thresholds) => thresholds.error_rate },
    rule: 'error_rate',
  },
  {
    title: '回應延遲',
    description: '整個系統，毫秒',
    isWide: true,
    lines: [
      { name: 'p50', color: '#7DA9F0', read: (point) => point.latency_ms?.p50 ?? null },
      { name: 'p95', color: BLUE, read: (point) => point.latency_ms?.p95 ?? null },
      { name: 'p99', color: '#123E8C', read: (point) => point.latency_ms?.p99 ?? null },
    ],
    format: (value) => `${formatNumber(value)} ms`,
    formatTick: formatNumber,
    limit: { name: 'p95 ', read: (thresholds) => thresholds.p95_ms },
    rule: 'latency_p95',
  },
  {
    title: 'RPS',
    description: '每秒請求數',
    lines: [{ color: BLUE, read: (point) => point.rps }],
    format: formatNumber,
  },
  {
    title: '即時連線數',
    description: '座位圖的 WebSocket 連線',
    lines: [{ color: BLUE, read: (point) => point.connections }],
    format: formatNumber,
  },
]

const STEPS = [1, 2, 3, 4, 5, 6, 8, 10]

/** 數量至少顯示到 10，刻度才不會出現小數。 */
const MIN_COUNT = 10

/**
 * 縱軸的上限：容得下所有數值與門檻線，且一半的刻度仍是容易閱讀的數字。
 *
 * `ceiling` 為比率的上限，沒有提供時視為數量。
 */
export function axisMax(values: readonly (number | null)[], limit = 0, ceiling?: number): number {
  // 門檻線上方保留文字的空間
  const minimum = Math.max(limit * 1.2, ceiling === undefined ? MIN_COUNT : 0)
  const needed = values.reduce<number>((max, value) => Math.max(max, value ?? 0), minimum)
  if (needed === 0) return ceiling ?? MIN_COUNT
  const unit = 10 ** Math.floor(Math.log10(needed))
  const step = STEPS.find((item) => item * unit >= needed) ?? 10
  return Math.min(ceiling ?? Infinity, step * unit)
}
