import { expect, test } from 'vitest'

import {
  formatDuration,
  formatMoney,
  formatPercent,
  formatPeriod,
  formatSeatRows,
  serviceFee,
} from './format'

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

test('比率較小時保留兩位小數', () => {
  expect([0, 0.00224, 0.01, 0.1794, 0.7, 1].map(formatPercent)).toEqual([
    '0%',
    '0.22%',
    '1%',
    '17.9%',
    '70%',
    '100%',
  ])
})

test('期間跨日時，結束時間加上日期', () => {
  const at = (day: number, second: number) => new Date(2020, 11, day, 12, 0, second).toISOString()
  expect(formatPeriod(at(24, 5), at(24, 41))).toBe('2020/12/24 12:00:05 至 12:00:41')
  expect(formatPeriod(at(24, 5), at(25, 0))).toBe('2020/12/24 12:00:05 至 2020/12/25 12:00:00')
})

test('相同一排的座位合併，不同區域或排分開', () => {
  const seat = (zone_code: string, row_label: string, seat_number: number) => ({
    zone_code,
    row_label,
    seat_number,
  })
  expect(
    formatSeatRows([seat('A', '26', 24), seat('B', '26', 7), seat('A', '26', 25), seat('A', '2', 1)]),
  ).toEqual(['A 區 26 排 24、25 號', 'B 區 26 排 7 號', 'A 區 2 排 1 號'])
})
