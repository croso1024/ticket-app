import { beforeEach, expect, test, vi } from 'vitest'

import { ApiError, TIMEOUT } from '@/api/errors'
import type { OrderRequest } from '@/api/orders'
import type { Order, OrderContent } from '@/api/types'

import { createIdempotencyKey, OrderPlacer, PreviousOrderFound } from './orderPlacer'

const ORDER = { id: 7 } as Order
const SEATS: OrderRequest = { event_id: 1, seat_ids: [2, 1] }
const OTHER_SEATS: OrderRequest = { event_id: 1, seat_ids: [3] }

const send = vi.fn<(body: OrderRequest, key: string) => Promise<Order>>()
const fetchOrders = vi.fn<() => Promise<OrderContent[]>>()
const wait = vi.fn<(milliseconds: number) => Promise<void>>()
let placer: OrderPlacer

beforeEach(() => {
  let count = 0
  send.mockReset()
  fetchOrders.mockReset()
  wait.mockReset().mockResolvedValue()
  placer = new OrderPlacer({ send, fetchOrders, wait, createKey: () => `key-${++count}` })
})

/** 已存在的訂單，座位為 `seats`，皆在 A 區。 */
const existing = (id: number, ...seats: number[]) =>
  ({ id, items: seats.map((seat_id) => ({ seat_id, zone_code: 'A' })) }) as OrderContent

const failWith = (code: string, times = 1) => {
  for (let i = 0; i < times; i++) send.mockRejectedValueOnce(new ApiError(code))
}
const usedKeys = () => send.mock.calls.map(([, key]) => key)

test('每次下單都使用新的 key', async () => {
  send.mockResolvedValue(ORDER)
  await placer.place(SEATS, [])
  await placer.place(SEATS, [])
  expect(usedKeys()).toEqual(['key-1', 'key-2'])
})

test.each(['seats_unavailable', 'purchase_limit_exceeded', 'sale_not_open', 'validation_failed', 'unauthenticated'])(
  '%s 後再次下單使用新的 key，且不自動重送',
  async (code) => {
    failWith(code)
    await expect(placer.place(SEATS, [])).rejects.toMatchObject({ code })
    expect(send).toHaveBeenCalledTimes(1)
    send.mockResolvedValueOnce(ORDER)
    await placer.place(SEATS, [])
    expect(usedKeys()).toEqual(['key-1', 'key-2'])
  },
)

test.each([TIMEOUT, 'network_error', 'internal_error', 'service_unavailable', 'idempotency_in_progress'])(
  '%s 時以相同的 key 自動重送',
  async (code) => {
    failWith(code)
    send.mockResolvedValueOnce(ORDER)
    const onUncertain = vi.fn()
    await expect(placer.place(SEATS, [], onUncertain)).resolves.toBe(ORDER)
    expect(usedKeys()).toEqual(['key-1', 'key-1'])
    expect(onUncertain).toHaveBeenCalledOnce()
  },
)

test('系統錯誤最多重送 2 次，之後由使用者再次送出時仍沿用相同的 key', async () => {
  failWith(TIMEOUT, 3)
  await expect(placer.place(SEATS, [])).rejects.toMatchObject({ code: TIMEOUT })
  expect(wait.mock.calls).toEqual([[1000], [3000]])
  send.mockResolvedValueOnce(ORDER)
  // 選取的順序不同，但內容相同
  await placer.place({ event_id: 1, seat_ids: [1, 2] }, [])
  expect(usedKeys()).toEqual(['key-1', 'key-1', 'key-1', 'key-1'])
  expect(fetchOrders).not.toHaveBeenCalled()
})

test('一直在處理中時停止確認，並保留 key', async () => {
  failWith('idempotency_in_progress', 11)
  await expect(placer.place(SEATS, [])).rejects.toMatchObject({ code: 'idempotency_in_progress' })
  send.mockResolvedValueOnce(ORDER)
  await placer.place(SEATS, [])
  expect(new Set(usedKeys())).toEqual(new Set(['key-1']))
})

test('結果不明後改選座位，先確認前一次沒有成功，再使用新的 key', async () => {
  failWith(TIMEOUT, 3)
  await expect(placer.place(SEATS, [5])).rejects.toThrow()
  fetchOrders.mockResolvedValueOnce([existing(5)])
  send.mockResolvedValueOnce(ORDER)
  await placer.place(OTHER_SEATS, [5])
  expect(fetchOrders).toHaveBeenCalledOnce()
  expect(usedKeys().at(-1)).toBe('key-2')
})

test('結果不明後改選座位，發現前一次已經成功時不再送出', async () => {
  failWith(TIMEOUT, 3)
  await expect(placer.place(SEATS, [5])).rejects.toThrow()
  fetchOrders.mockResolvedValueOnce([existing(7), existing(5)])
  const error = await placer.place(OTHER_SEATS, [5]).catch((reason: unknown) => reason)
  expect(error).toBeInstanceOf(PreviousOrderFound)
  expect((error as PreviousOrderFound).orderId).toBe(7)
  expect(send).toHaveBeenCalledTimes(3)
})

test('結果不明後無法重新取得訂單時不送出，下次仍會再確認', async () => {
  failWith(TIMEOUT, 3)
  await expect(placer.place(SEATS, [])).rejects.toThrow()
  fetchOrders.mockRejectedValueOnce(new ApiError('service_unavailable'))
  await expect(placer.place(OTHER_SEATS, [])).rejects.toMatchObject({ code: 'service_unavailable' })
  expect(send).toHaveBeenCalledTimes(3)
  fetchOrders.mockResolvedValueOnce([])
  send.mockResolvedValueOnce(ORDER)
  await placer.place(OTHER_SEATS, [])
  expect(fetchOrders).toHaveBeenCalledTimes(2)
})

test('key 符合後端的格式且不重複', () => {
  const keys = Array.from({ length: 100 }, createIdempotencyKey)
  expect(new Set(keys).size).toBe(100)
  expect(keys.every((key) => /^[0-9a-f]{32}$/.test(key))).toBe(true)
})

test.each<[string, OrderRequest]>([
  ['指定座位', SEATS],
  ['系統配位', { event_id: 1, zone_code: 'A', quantity: 2 }],
])('不知道送出前有哪些訂單時，比對內容判斷前一次是否成功：%s', async (_, body) => {
  failWith(TIMEOUT, 3)
  await expect(placer.place(body, null)).rejects.toThrow()
  fetchOrders.mockResolvedValueOnce([existing(6, 9), existing(7, 1, 2)])
  await expect(placer.place(OTHER_SEATS, null)).rejects.toMatchObject({ orderId: 7 })
  expect(send).toHaveBeenCalledTimes(3)
})

test('不知道送出前有哪些訂單，且沒有內容相同的訂單時，照常送出', async () => {
  failWith(TIMEOUT, 3)
  await expect(placer.place(SEATS, null)).rejects.toThrow()
  fetchOrders.mockResolvedValueOnce([existing(6, 9)])
  send.mockResolvedValueOnce(ORDER)
  await placer.place(OTHER_SEATS, null)
  expect(usedKeys().at(-1)).toBe('key-2')
})

test('結果不明後重送得到憑證失效，不能說明前一次的結果，因此保留 key', async () => {
  failWith(TIMEOUT)
  failWith('unauthenticated')
  await expect(placer.place(SEATS, [])).rejects.toMatchObject({ code: 'unauthenticated' })
  send.mockResolvedValueOnce(ORDER)
  await placer.place(SEATS, [])
  expect(usedKeys()).toEqual(['key-1', 'key-1', 'key-1'])
})

test('結果不明後得到明確的業務失敗時，下次使用新的 key', async () => {
  failWith(TIMEOUT)
  failWith('seats_unavailable')
  await expect(placer.place(SEATS, [])).rejects.toMatchObject({ code: 'seats_unavailable' })
  send.mockResolvedValueOnce(ORDER)
  await placer.place(SEATS, [])
  expect(usedKeys()).toEqual(['key-1', 'key-1', 'key-2'])
})
