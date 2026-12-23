import { expect, test } from 'vitest'

import { TIMEZONES } from './timezones'

test('以常用的時區開頭，且沒有重複', () => {
  expect(TIMEZONES.slice(0, 2)).toEqual(['Asia/Taipei', 'UTC'])
  expect(TIMEZONES).toContain('America/New_York')
  expect(new Set(TIMEZONES).size).toBe(TIMEZONES.length)
})

test('使用後端接受的名稱，而不是改名前的名稱', () => {
  expect(TIMEZONES).toEqual(expect.arrayContaining(['Asia/Kolkata', 'Asia/Ho_Chi_Minh', 'Europe/Kyiv']))
  expect(TIMEZONES).not.toContain('Asia/Calcutta')
  expect(TIMEZONES).not.toContain('Asia/Saigon')
  expect(TIMEZONES).not.toContain('Europe/Kiev')
})
