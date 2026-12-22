import { expect, test } from 'vitest'

import type { OrderStatus, PaymentStatus } from '@/api/types'

import { orderScene, pollInterval, type OrderScene } from './orderState'

const NOW = Date.parse('2026-12-24T04:00:00Z')

function order(status: OrderStatus, payment: PaymentStatus | null, times: { hold?: number; saleEnd?: number } = {}) {
  const at = (seconds: number) => new Date(NOW + seconds * 1000).toISOString()
  return {
    status,
    payment: payment && { id: 1, status: payment },
    hold_expires_at: at(times.hold ?? 60),
    event: { id: 1, title: '活動', sale_ends_at: at(times.saleEnd ?? 3600) },
  }
}

test.each<[OrderStatus, PaymentStatus | null, OrderScene, number | false]>([
  ['pending_payment', null, 'pending', 60_000],
  ['pending_payment', 'failed', 'failed', 60_000],
  ['payment_processing', 'processing', 'processing', 1000],
  ['paid', 'succeeded', 'paid', false],
  ['expired', null, 'expired', false],
  ['expired', 'failed', 'expired', false],
  ['expired', 'processing', 'checking', 5000],
  ['expired', 'refund_pending', 'refunding', 5000],
  ['expired', 'refunded', 'refunded', false],
  ['cancelled', null, 'cancelled', false],
  ['cancelled', 'failed', 'cancelled', false],
  ['cancelled', 'refund_pending', 'refunding', 5000],
  ['cancelled', 'refunded', 'refunded', false],
])('訂單 %s、付款 %s 顯示為 %s，查詢間隔 %s', (status, payment, scene, interval) => {
  expect(orderScene(order(status, payment), NOW)).toBe(scene)
  expect(pollInterval(order(status, payment), NOW)).toBe(interval)
})

test.each<[OrderStatus, PaymentStatus | null]>([
  ['pending_payment', null],
  ['pending_payment', 'failed'],
  ['payment_processing', 'processing'],
])('倒數歸零後，%s 顯示確認中並每秒查詢，不自行判斷逾時', (status, payment) => {
  const due = order(status, payment, { hold: 0 })
  expect(orderScene(due, NOW)).toBe('confirming')
  expect(pollInterval(due, NOW)).toBe(1000)
})

test('等待付款時，在期限到達的時間點查詢一次', () => {
  expect(pollInterval(order('pending_payment', null, { hold: 12 }), NOW)).toBe(12_000)
  // 超過 setInterval 的上限時會立即執行，造成不斷查詢
  expect(pollInterval(order('pending_payment', null, { hold: 86_400 * 30 }), NOW)).toBe(86_400_000)
})

test('已結束的訂單不受鎖位期限影響', () => {
  expect(orderScene(order('paid', 'succeeded', { hold: -60 }), NOW)).toBe('paid')
  expect(orderScene(order('cancelled', null, { hold: -60 }), NOW)).toBe('cancelled')
})

test('售票結束後，已付款的訂單無法自行取消', () => {
  expect(orderScene(order('paid', 'succeeded', { saleEnd: 0 }), NOW)).toBe('paid_ended')
})
