import { expect, test } from 'vitest'

import { emptyPoint } from '@/mocks/monitoring'
import { metricPoint } from '@/test/monitoring'

import { dataAge, extendToNow, findGaps, isWarmingUp, latestIndex } from './timeline'

const START = Date.parse('2026-12-24T04:00:00Z')
const at = (second: number) => new Date(START + second * 1000).toISOString()

/** 每個字元為一秒：`x` 有資料，`-` 沒有資料，`0` 有資料但沒有流量。 */
const timeline = (text: string) =>
  [...text].map((char, i) =>
    char === '-'
      ? emptyPoint(at(i))
      : metricPoint(char === '0' ? { at: at(i), rps: 0, latency_ms: null, error_rate: null } : { at: at(i) }),
  )
const describeData = (points: ReturnType<typeof timeline>) =>
  points.map(({ rps }) => (rps === null ? '-' : 'x')).join('')

test('資料的時間以最新一筆有資料的秒數計算，沒有流量也算有資料', () => {
  expect(dataAge(timeline('xxx--'), START + 12_900)).toBe(10)
  expect(dataAge(timeline('xx000'), START + 6000)).toBe(2)
  expect(dataAge(timeline('-----'), START)).toBeNull()
  // 這台電腦的時間差距是估計值，不可顯示負數
  expect(dataAge(timeline('xxx'), START)).toBe(0)
  expect(latestIndex(timeline('x-x-'))).toBe(2)
})

test('無法取得新的區間時，區間仍隨時間往後移動', () => {
  const extended = extendToNow(timeline('xxxxxxx-'), 4)
  expect(describeData(extended)).toBe('xxxx----')
  expect(extended.map((point) => point.at)).toEqual(Array.from({ length: 8 }, (_, i) => at(i + 3)))
  expect(describeData(extendToNow(timeline('xxxx'), 100))).toBe('----')
  expect(describeData(extendToNow(timeline('xx--'), 2))).toBe('xx--')
})

test('找出沒有資料的區段，忽略短暫的空白', () => {
  expect(findGaps(timeline('------xx--xx-----x-----'))).toEqual([
    { from: 0, to: 5, kind: 'leading' },
    { from: 12, to: 16, kind: 'middle' },
    { from: 18, to: 22, kind: 'trailing' },
  ])
  expect(findGaps(timeline('-----'))).toEqual([{ from: 0, to: 4, kind: 'trailing' }])
  expect(findGaps(timeline('x00000x'))).toEqual([])
})

test('開始有資料的第一分鐘為正在累積', () => {
  expect(isWarmingUp(timeline('-'.repeat(241) + 'x'.repeat(59)))).toBe(true)
  expect(isWarmingUp(timeline('-'.repeat(240) + 'x'.repeat(60)))).toBe(false)
  expect(isWarmingUp(timeline('x'.repeat(10)))).toBe(false)
})
