import { expect, test } from 'vitest'

import type { ExportJob } from '@/api/types'

import { exportPercent, exportState, type ExportState } from './exportState'

const EXPIRES_AT = '2020-12-25T01:31:00Z'
const jobOf = (fields: Partial<ExportJob>): ExportJob => ({
  id: 1,
  event_id: 1,
  timezone: 'UTC',
  status: 'running',
  total_rows: null,
  processed_rows: 0,
  failure_reason: null,
  created_at: '2020-12-24T01:30:00Z',
  started_at: null,
  finished_at: null,
  expires_at: null,
  ...fields,
})

test.each<[string, Partial<ExportJob>, ExportState]>([
  ['等待', { status: 'pending' }, 'pending'],
  ['還不知道總數', {}, 'running'],
  ['寫入中', { total_rows: 10, processed_rows: 9 }, 'running'],
  ['全部寫入', { total_rows: 10, processed_rows: 10 }, 'saving'],
  ['沒有訂單', { total_rows: 0 }, 'saving'],
  ['失敗', { status: 'failed', total_rows: 10, processed_rows: 10 }, 'failed'],
])('%s', (_, fields, expected) => {
  expect(exportState(jobOf(fields), 0)).toBe(expected)
})

test('到達期限的那一刻起即為過期', () => {
  const job = jobOf({ status: 'succeeded', expires_at: EXPIRES_AT })
  expect(exportState(job, Date.parse(EXPIRES_AT) - 1)).toBe('ready')
  expect(exportState(job, Date.parse(EXPIRES_AT))).toBe('expired')
})

test('百分比無條件捨去；沒有總數或總數為 0 時不計算', () => {
  expect(exportPercent(jobOf({ total_rows: 500_000, processed_rows: 312_000 }))).toBe(62)
  expect(exportPercent(jobOf({ total_rows: 1000, processed_rows: 999 }))).toBe(99)
  expect(exportPercent(jobOf({ total_rows: 0 }))).toBeNull()
  expect(exportPercent(jobOf({}))).toBeNull()
})
