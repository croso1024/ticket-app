import { afterEach, beforeEach, expect, test, vi } from 'vitest'

import { ApiError } from '@/api/errors'
import type { SeatSnapshot, SeatState, SeatStatus } from '@/api/types'

import { SeatSync, type StreamHandlers, type SyncStatus } from './seatSync'

/** 測試中的一條連線。 */
class FakeStream {
  isClosed = false
  readonly handlers: StreamHandlers

  constructor(handlers: StreamHandlers) {
    this.handlers = handlers
  }

  send(message: unknown) {
    this.handlers.onMessage(typeof message === 'string' ? message : JSON.stringify(message))
  }
}

interface PendingFetch {
  signal: AbortSignal
  resolve: (snapshot: SeatSnapshot) => void
  reject: (error: unknown) => void
}

let streams: FakeStream[]
let fetches: PendingFetch[]
let random: number
let sync: SeatSync
const onUnauthenticated = vi.fn()
const onReconnected = vi.fn()

const stream = () => streams.at(-1) as FakeStream
const status = (): SyncStatus => sync.getState().status
const seatStatus = (id: number) => sync.getState().seats?.get(id)?.status

const seat = (seat_id: number, status: SeatStatus, version: number): SeatState => ({ seat_id, status, version })
const seats = (from_seq: number, to_seq: number, ...changes: SeatState[]) => ({
  type: 'seats',
  from_seq,
  to_seq,
  changes,
})
/** `transit` 為由送出到收到的時間差，包含兩端時鐘的差異。 */
const heartbeat = (seq: number, delayed = false, transit = 0) => ({
  type: 'heartbeat',
  seq,
  delayed,
  sent_at: new Date(Date.now() - transit).toISOString(),
})

/** 完成最後一次取得座位狀態的請求。 */
async function respond(seq: number, ...states: SeatState[]) {
  fetches.at(-1)?.resolve({ event_id: 1, seq, seats: states })
  await vi.advanceTimersByTimeAsync(0)
}

async function fail(error: unknown) {
  fetches.at(-1)?.reject(error)
  await vi.advanceTimersByTimeAsync(0)
}

/** 連線並取得第一份狀態：序號 100，座位 1 與 2 可購買。 */
async function goLive() {
  sync.start()
  stream().handlers.onOpen()
  await respond(100, seat(1, 'available', 1), seat(2, 'available', 1))
  expect(status()).toBe('live')
}

beforeEach(() => {
  vi.useFakeTimers()
  streams = []
  fetches = []
  random = 0
  onUnauthenticated.mockReset()
  onReconnected.mockReset()
  sync = new SeatSync({
    connect: (handlers) => {
      const created = new FakeStream(handlers)
      streams.push(created)
      return () => {
        created.isClosed = true
      }
    },
    fetchSnapshot: (signal) =>
      new Promise((resolve, reject) => fetches.push({ signal, resolve, reject })),
    onUnauthenticated,
    onReconnected,
    random: () => random,
  })
})

afterEach(() => {
  sync.stop()
  vi.useRealTimers()
})

test('連線建立後才取得座位狀態，期間的事件於取得後套用', async () => {
  sync.start()
  expect(fetches).toHaveLength(0)
  stream().handlers.onOpen()
  expect(status()).toBe('connecting')
  stream().send(seats(99, 100, seat(1, 'held', 2))) // 已包含在座位狀態內
  stream().send(seats(101, 102, seat(2, 'sold', 3)))
  await respond(100, seat(1, 'available', 3), seat(2, 'held', 2))
  expect([seatStatus(1), seatStatus(2), status()]).toEqual(['available', 'sold', 'live'])
  expect(fetches).toHaveLength(1)
})

test('套用連續的事件', async () => {
  await goLive()
  stream().send(seats(101, 101, seat(1, 'held', 2)))
  stream().send(seats(102, 104, seat(1, 'sold', 3), seat(2, 'held', 2)))
  expect([seatStatus(1), seatStatus(2)]).toEqual(['sold', 'held'])
  expect(fetches).toHaveLength(1)
})

test('重複與較舊的訊息直接忽略', async () => {
  await goLive()
  stream().send(seats(101, 102, seat(1, 'held', 2)))
  stream().send(seats(101, 102, seat(1, 'sold', 9)))
  stream().send(seats(90, 95, seat(2, 'sold', 9)))
  expect([seatStatus(1), seatStatus(2)]).toEqual(['held', 'available'])
  expect(fetches).toHaveLength(1)
})

test('部分重疊的訊息照常套用，並忽略 version 較舊的座位', async () => {
  await goLive()
  stream().send(seats(101, 102, seat(1, 'sold', 3)))
  stream().send(seats(102, 104, seat(1, 'held', 2), seat(2, 'held', 2)))
  expect([seatStatus(1), seatStatus(2)]).toEqual(['sold', 'held'])
  expect(fetches).toHaveLength(1)
})

test('只漏了一則事件也會重新取得，期間保留原本的座位並暫存事件', async () => {
  await goLive()
  await vi.advanceTimersByTimeAsync(5000)
  stream().send(seats(102, 102, seat(1, 'sold', 3)))
  await vi.advanceTimersByTimeAsync(0)
  expect(fetches).toHaveLength(2)
  expect([status(), seatStatus(1)]).toEqual(['resyncing', 'available'])
  stream().send(seats(103, 103, seat(2, 'held', 2)))
  await respond(101, seat(1, 'held', 2), seat(2, 'available', 1))
  expect([seatStatus(1), seatStatus(2), status()]).toEqual(['sold', 'held', 'live'])
})

test('暫存的事件之間也有遺漏時再次重新取得，且不會連續送出請求', async () => {
  await goLive()
  await vi.advanceTimersByTimeAsync(5000)
  stream().send(seats(105, 105, seat(1, 'sold', 5)))
  await vi.advanceTimersByTimeAsync(0)
  await respond(102, seat(1, 'held', 2))
  expect(status()).toBe('resyncing')
  await vi.advanceTimersByTimeAsync(999)
  expect(fetches).toHaveLength(2)
  await vi.advanceTimersByTimeAsync(1)
  expect(fetches).toHaveLength(3)
  await respond(104, seat(1, 'held', 4))
  expect([seatStatus(1), status()]).toEqual(['sold', 'live'])
})

test('heartbeat 的序號較新時，代表遺失了最後一則訊息', async () => {
  await goLive()
  await vi.advanceTimersByTimeAsync(5000)
  stream().send(heartbeat(100))
  stream().send(heartbeat(99))
  expect(status()).toBe('live')
  stream().send(heartbeat(101))
  await vi.advanceTimersByTimeAsync(0)
  expect(fetches).toHaveLength(2)
  await respond(101, seat(1, 'held', 2))
  expect([seatStatus(1), status()]).toEqual(['held', 'live'])
})

test('heartbeat 回報延遲時改變狀態，恢復後還原', async () => {
  await goLive()
  stream().send(heartbeat(100, true))
  expect(status()).toBe('delayed')
  stream().send(heartbeat(100))
  expect(status()).toBe('live')
})

test('收到 resync 時隨機等待 0～2 秒', async () => {
  await goLive()
  await vi.advanceTimersByTimeAsync(5000)
  random = 0.9
  stream().send({ type: 'resync' })
  expect(status()).toBe('resyncing')
  await vi.advanceTimersByTimeAsync(1799)
  expect(fetches).toHaveLength(1)
  await vi.advanceTimersByTimeAsync(1)
  expect(fetches).toHaveLength(2)
})

test('取得期間收到 resync 時，完成後再重新取得一次', async () => {
  await goLive()
  await vi.advanceTimersByTimeAsync(5000)
  stream().send(heartbeat(101))
  random = 0.75
  stream().send({ type: 'resync' })
  stream().send({ type: 'resync' })
  await respond(101, seat(1, 'held', 2))
  expect([seatStatus(1), status(), fetches.length]).toEqual(['held', 'resyncing', 2])
  await vi.advanceTimersByTimeAsync(1500)
  await respond(110, seat(1, 'sold', 4))
  expect([seatStatus(1), status(), fetches.length]).toEqual(['sold', 'live', 3])
})

test('持續收到 resync 時，座位仍會定期更新', async () => {
  await goLive()
  random = 1
  for (let i = 0; i < 10; i++) {
    stream().send({ type: 'resync' })
    await vi.advanceTimersByTimeAsync(1500)
    await respond(110 + i, seat(1, 'held', 2 + i))
  }
  expect(sync.getState().seats?.get(1)?.version).toBeGreaterThan(5)
})

test('斷線後重新連線並重新取得，期間保留原本的座位', async () => {
  await goLive()
  stream().handlers.onClose(1006)
  expect([status(), seatStatus(1)]).toEqual(['reconnecting', 'available'])
  await vi.advanceTimersByTimeAsync(500)
  expect(streams).toHaveLength(2)
  stream().handlers.onOpen()
  expect(status()).toBe('reconnecting')
  // 距離上一次取得不到 1 秒
  expect(fetches).toHaveLength(1)
  await vi.advanceTimersByTimeAsync(500)
  expect(onReconnected).not.toHaveBeenCalled()
  await respond(120, seat(1, 'sold', 3))
  expect([status(), seatStatus(1)]).toEqual(['live', 'sold'])
  // 同時更新自己的訂單（R4）
  expect(onReconnected).toHaveBeenCalledOnce()
})

test('連上並取得狀態後隨即中斷的連線，間隔仍會拉長', async () => {
  await goLive()
  random = 0
  for (let elapsed = 0; elapsed < 60_000; elapsed += 100) {
    const last = fetches.length
    if (streams.at(-1)?.isClosed === false) {
      stream().handlers.onOpen()
      if (fetches.length > last) await respond(100)
      stream().handlers.onClose(1011)
    }
    await vi.advanceTimersByTimeAsync(100)
  }
  // 間隔固定時會超過 100 次
  expect(streams.length).toBeLessThan(15)
})

test('持續無法連線時間隔加倍，最長 15 秒，恢復一段時間後重新計算', async () => {
  await goLive()
  random = 1
  const delays: number[] = []
  stream().handlers.onClose(1006)
  for (let i = 0; i < 6; i++) {
    const count = streams.length
    const startedAt = Date.now()
    while (streams.length === count) await vi.advanceTimersByTimeAsync(100)
    delays.push(Date.now() - startedAt)
    stream().handlers.onClose(1006)
  }
  expect(delays).toEqual([1000, 2000, 4000, 8000, 15_000, 15_000])
  await vi.advanceTimersByTimeAsync(15_000)
  stream().handlers.onOpen()
  await respond(120)
  for (let i = 0; i < 3; i++) {
    await vi.advanceTimersByTimeAsync(5000)
    stream().send(heartbeat(120))
  }
  const count = streams.length
  stream().handlers.onClose(1006)
  await vi.advanceTimersByTimeAsync(1000)
  expect(streams).toHaveLength(count + 1)
})

test('超過 15 秒沒有任何訊息時主動重新連線', async () => {
  await goLive()
  await vi.advanceTimersByTimeAsync(14_000)
  stream().send(heartbeat(100))
  await vi.advanceTimersByTimeAsync(14_999)
  expect(status()).toBe('live')
  await vi.advanceTimersByTimeAsync(1)
  expect([status(), streams[0]?.isClosed]).toEqual(['reconnecting', true])
  // 舊連線之後的事件不可影響新的連線
  await vi.advanceTimersByTimeAsync(500)
  streams[0]?.send(seats(101, 101, seat(1, 'sold', 9)))
  streams[0]?.handlers.onClose(1006)
  expect([streams.length, seatStatus(1)]).toEqual([2, 'available'])
})

test('訊息在途中積壓超過 5 秒時重新連線，捨棄較舊的內容', async () => {
  await goLive()
  stream().send(heartbeat(100, false, 200))
  // 積壓逐漸增加，期間持續收到訊息，因此其他檢查都不會發現
  await vi.advanceTimersByTimeAsync(5000)
  stream().send(heartbeat(100, false, 5200))
  expect(status()).toBe('live')
  await vi.advanceTimersByTimeAsync(5000)
  stream().send(heartbeat(100, false, 5201))
  expect([status(), streams[0]?.isClosed]).toEqual(['reconnecting', true])
  // 新的連線重新計算，不沿用先前的基準
  await vi.advanceTimersByTimeAsync(500)
  stream().handlers.onOpen()
  await respond(100, seat(1, 'available', 1))
  stream().send(heartbeat(100, false, 9000))
  expect([streams.length, status()]).toEqual([2, 'live'])
})

test.each([
  ['快', -3_600_000],
  ['慢', 3_600_000],
])('伺服器的時鐘%s一小時，不影響積壓的判斷', async (_, offset) => {
  await goLive()
  stream().send(heartbeat(100, false, offset))
  stream().send(heartbeat(100, false, offset + 4000))
  expect(status()).toBe('live')
  stream().send(heartbeat(100, false, offset + 5001))
  expect(status()).toBe('reconnecting')
})

test('一直沒有連上時也會重試', async () => {
  sync.start()
  await vi.advanceTimersByTimeAsync(15_000)
  expect([status(), streams[0]?.isClosed]).toEqual(['reconnecting', true])
  await vi.advanceTimersByTimeAsync(500)
  expect(streams).toHaveLength(2)
})

test('4401 通知憑證失效；4404 顯示找不到活動且不重連', async () => {
  await goLive()
  stream().handlers.onClose(4401)
  expect(onUnauthenticated).toHaveBeenCalledOnce()
  await vi.advanceTimersByTimeAsync(500)
  stream().handlers.onClose(4404)
  expect(status()).toBe('not_found')
  await vi.advanceTimersByTimeAsync(60_000)
  expect(streams).toHaveLength(2)
})

test('取得座位狀態失敗時拉長間隔重試', async () => {
  sync.start()
  stream().handlers.onOpen()
  random = 1
  await fail(new ApiError('service_unavailable'))
  await vi.advanceTimersByTimeAsync(1000)
  expect(fetches).toHaveLength(2)
  await fail(new ApiError('service_unavailable'))
  await vi.advanceTimersByTimeAsync(1999)
  expect(fetches).toHaveLength(2)
  await vi.advanceTimersByTimeAsync(1)
  expect(fetches).toHaveLength(3)
  await respond(100, seat(1, 'held', 2))
  expect(status()).toBe('live')
})

test('取得座位狀態時得知憑證失效或活動不存在', async () => {
  sync.start()
  stream().handlers.onOpen()
  await fail(new ApiError('unauthenticated'))
  expect(onUnauthenticated).toHaveBeenCalledOnce()
  await vi.advanceTimersByTimeAsync(1000)
  await fail(new ApiError('not_found'))
  expect(status()).toBe('not_found')
  expect(stream().isClosed).toBe(true)
})

test('無法辨識的訊息不影響畫面，但仍視為連線正常', async () => {
  await goLive()
  await vi.advanceTimersByTimeAsync(14_000)
  for (const data of ['not json', 'null', '{"type":"new"}', '{"type":"seats"}']) stream().send(data)
  await vi.advanceTimersByTimeAsync(14_000)
  expect([status(), streams.length]).toEqual(['live', 1])
})

test('停止後不再連線，也不套用尚未完成的請求', async () => {
  sync.start()
  stream().handlers.onOpen()
  sync.stop()
  expect(fetches[0]?.signal.aborted).toBe(true)
  await respond(100, seat(1, 'held', 2))
  await vi.advanceTimersByTimeAsync(60_000)
  expect([sync.getState().seats, streams.length]).toEqual([null, 1])
})
