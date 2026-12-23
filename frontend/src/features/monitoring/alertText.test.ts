import { expect, test } from 'vitest'

import { alertOf } from '@/test/monitoring'

import { alertBody, mainImpact, resolvedTitle } from './alertText'

const EVENT = { id: 3, title: '冬日星光演唱會' }
const purchase = alertOf({
  rule: 'purchase_failure_rate',
  target: 'event:3',
  event: EVENT,
  value: 0.82,
  threshold: 0.7,
})

test.each([
  [alertOf({ rule: 'error_rate', value: 0.0523, threshold: 0.01 }), '全站目前 5.23%，超過 1%。'],
  [alertOf({ rule: 'latency_p95', value: 2512, threshold: 2000 }), '全站的 p95 目前 2,512 ms，超過 2,000 ms。'],
  [purchase, '冬日星光演唱會目前 82%，超過 70%。'],
  [alertOf({ rule: 'late_payment_rate', value: 0.12, threshold: 0.1 }), '12% 的付款在訂單逾時後才成功，超過 10%。'],
])('依規則的單位說明數值與門檻（%#）', (alert, expected) => {
  expect(alertBody(alert)).toContain(expected)
})

test.each([
  ['release_expired_orders', '過期未處理的訂單已等待 11 秒'],
  ['number_seat_events', '座位的變化已等待 11 秒'],
  ['query_payment_results', '尚未確認結果的付款已等待 11 秒'],
  ['refund_payments', '待執行的退款已等待 11 秒'],
  ['import_seats', '待執行的匯入已等待 11 秒'],
  ['export_orders', '待執行的匯出已等待 11 秒'],
  ['something_new', 'something_new已等待 11 秒'],
])('背景工作 %s 有各自的說明', (target, expected) => {
  const alert = alertOf({ rule: 'background_stalled', target, value: 10.3, threshold: 10 })
  expect(alertBody(alert)).toContain(`${expected}，超過 10 秒。`)
})

test('已結束的告警列出對象', () => {
  expect(resolvedTitle(purchase)).toBe('購票失敗率過高，冬日星光演唱會')
  expect(resolvedTitle(alertOf({ rule: 'latency_p95' }))).toBe('回應延遲過高，全站')
  expect(resolvedTitle(alertOf({ rule: 'background_stalled', target: 'refund_payments' }))).toBe(
    '背景工作停滯，退款',
  )
})

test('多項告警時顯示最需要注意的影響', () => {
  const stalled = alertOf({ rule: 'background_stalled', target: 'export_orders' })
  expect(mainImpact([stalled, purchase])).toBe('使用者可能買不到票')
  expect(mainImpact([])).toBeNull()
})
