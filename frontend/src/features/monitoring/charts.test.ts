import { expect, test } from 'vitest'

import { axisMax } from './charts'

test.each([
  // 門檻線永遠在範圍內，且上方保留文字的空間
  { values: [0.002], limit: 0.01, ceiling: 1, expected: 0.02 },
  { values: [430, 980], limit: 2000, ceiling: undefined, expected: 3000 },
  { values: [2900], limit: 2000, ceiling: undefined, expected: 3000 },
  { values: [0.9], limit: 0.7, ceiling: 1, expected: 1 },
  { values: [1], limit: 0.95, ceiling: 1, expected: 1 },
  { values: [1840, null], limit: undefined, ceiling: undefined, expected: 2000 },
  // 刻度不出現半個連線
  { values: [5], limit: undefined, ceiling: undefined, expected: 10 },
  { values: [11], limit: undefined, ceiling: undefined, expected: 20 },
  // 沒有流量
  { values: [0, null], limit: undefined, ceiling: undefined, expected: 10 },
  { values: [], limit: undefined, ceiling: undefined, expected: 10 },
])('縱軸的上限 $values，門檻 $limit', ({ values, limit, ceiling, expected }) => {
  expect(axisMax(values, limit, ceiling)).toBeCloseTo(expected)
})
