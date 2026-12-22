import { expect, test } from 'vitest'

import { formatDuration, formatMoney, serviceFee } from './format'

test.each([
  [9600, 480],
  [0, 0],
  [9, 0],
  [10, 1], // 0.5 進位
  [29, 1],
  [30, 2],
  [40_000_000, 2_000_000],
])('票價 %i 的服務費為 %i', (subtotal, fee) => {
  expect(serviceFee(subtotal)).toBe(fee)
})

test('金額與倒數的格式', () => {
  expect(formatMoney(10080)).toBe('NT$10,080')
  expect([0, 252, 3876, 86_400 * 3 + 5].map(formatDuration)).toEqual([
    '00:00',
    '04:12',
    '01:04:36',
    '3 天 00:00:05',
  ])
})
