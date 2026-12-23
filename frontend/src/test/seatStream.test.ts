// @vitest-environment node
/**
 * 以真正的 `SeatSync` 連線到 compose.test.yaml 啟動的 Gateway、兩個 API 副本與 worker，
 * 確認斷線重連後畫面正確。在本機直接執行時沒有這些服務，因此略過。
 */
import { afterAll, afterEach, beforeAll, describe, expect, test, vi } from 'vitest'

import type { SeatSnapshot } from '@/api/types'
import { SeatSync, type SeatStates } from '@/features/seats/sync/seatSync'

import { server } from './server'

const GATEWAY_URL = process.env.STACK_GATEWAY_URL ?? ''
const ALLOWED_ORIGIN = 'http://localhost:8080'

const SEATS = 60
const BUYERS = 6
const VIEWERS = 5
const PURCHASES = 25
const CUTS_PER_VIEWER = 2

class Client {
  private cookie = ''

  async request<T>(method: string, path: string, body?: object, headers = {}): Promise<T> {
    const isForm = body instanceof FormData
    const response = await fetch(`${GATEWAY_URL}/api/v1${path}`, {
      method,
      headers: {
        ...(body && !isForm ? { 'Content-Type': 'application/json' } : {}),
        ...this.headers,
        ...headers,
      },
      body: isForm ? body : body && JSON.stringify(body),
    })
    const text = await response.text()
    if (!response.ok) throw new Error(text)
    const [cookie] = response.headers.getSetCookie()
    if (cookie) this.cookie = cookie.split(';')[0] ?? ''
    return (text ? JSON.parse(text) : undefined) as T
  }

  get headers() {
    return { Cookie: this.cookie, Origin: ALLOWED_ORIGIN }
  }
}

async function signUp(): Promise<Client> {
  const client = new Client()
  const account = { email: `${crypto.randomUUID()}@example.com`, password: 'correct-password' }
  await client.request('POST', '/auth/register', account)
  await client.request('POST', '/auth/login', account)
  return client
}

/** 建立活動、匯入座位並發布，全部經由公開的 API。 */
async function openSale(owner: Client): Promise<number> {
  const hour = 3_600_000
  const event = await owner.request<{ id: number; version: number }>('POST', '/events', {
    title: '即時座位測試',
    category: '測試',
    venue: '測試',
    sale_starts_at: new Date(Date.now() - hour).toISOString(),
    sale_ends_at: new Date(Date.now() + hour).toISOString(),
    zones: [{ zone_code: 'A', price: 100 }],
  })
  const rows = Array.from({ length: SEATS }, (_, index) => `A,1,${index + 1}`)
  const form = new FormData()
  form.append('file', new Blob([['zone_code,row_label,seat_number', ...rows].join('\n')]), 'seats.csv')
  const job = await owner.request<{ id: number }>('POST', `/events/${event.id}/imports`, form)
  await vi.waitFor(
    async () => {
      const { status } = await owner.request<{ status: string }>(
        'GET',
        `/events/${event.id}/imports/${job.id}`,
      )
      expect(status).toBe('succeeded')
    },
    { timeout: 10_000, interval: 200 },
  )
  await owner.request('POST', `/events/${event.id}/publish`, { version: event.version })
  return event.id
}

/** 反覆購票，多數隨即取消，讓座位持續變化。 */
async function keepBuying(buyer: Client, eventId: number): Promise<void> {
  for (let index = 0; index < PURCHASES; index += 1) {
    try {
      const order = await buyer.request<{ id: number }>(
        'POST',
        '/orders',
        { event_id: eventId, zone_code: 'A', quantity: 1 + (index % 3) },
        { 'Idempotency-Key': crypto.randomUUID() },
      )
      if (index % 5 !== 0) await buyer.request('POST', `/orders/${order.id}/cancel`)
    } catch (error) {
      // 已達限購或座位不足是正常的結果
      expect(String(error)).toMatch(/purchase_limit_exceeded|seats_unavailable/)
    }
    await new Promise((resolve) => setTimeout(resolve, 100))
  }
}

class Viewer {
  snapshots = 0
  reconnections = 0
  cut: () => void = () => undefined
  readonly sync: SeatSync

  constructor(client: Client, eventId: number) {
    this.sync = new SeatSync({
      connect: ({ onOpen, onMessage, onClose }) => {
        const url = `${GATEWAY_URL.replace('http', 'ws')}/api/v1/events/${eventId}/seats/stream`
        // 標準的 WebSocket 不能指定標頭，這是 Node 額外支援的參數
        const socket = new WebSocket(url, { headers: client.headers } as unknown as string[])
        socket.onopen = onOpen
        socket.onmessage = (event) => onMessage(event.data)
        socket.onclose = (event) => onClose(event.code)
        // 如同網路中斷：畫面立即得知斷線，之後的訊息全部遺失
        this.cut = () => {
          socket.close()
          onClose(1006)
        }
        return () => socket.close()
      },
      fetchSnapshot: () => {
        this.snapshots += 1
        return client.request<SeatSnapshot>('GET', `/events/${eventId}/seats/status`)
      },
      onUnauthenticated: () => {
        throw new Error('憑證不應失效')
      },
      onReconnected: () => {
        this.reconnections += 1
      },
    })
    this.sync.start()
  }

  get seats() {
    return sorted(this.sync.getState().seats)
  }
}

const sorted = (seats: SeatStates | null) =>
  [...(seats?.values() ?? [])].sort((a, b) => a.seat_id - b.seat_id)

describe.skipIf(!GATEWAY_URL)('經由 Gateway 的即時座位', () => {
  const viewers: Viewer[] = []
  // 停用 mock，還原為 Node 內建的 fetch 與 WebSocket。結束前重新啟用，由 setup.ts 關閉
  beforeAll(() => server.close())
  afterAll(() => server.listen())
  afterEach(() => viewers.splice(0).forEach(({ sync }) => sync.stop()))

  test('持續搶票且反覆斷線後，每個畫面都與後端相同', { timeout: 60_000 }, async () => {
    const owner = await signUp()
    const eventId = await openSale(owner)
    const buyers = await Promise.all(Array.from({ length: BUYERS }, signUp))
    for (let index = 0; index < VIEWERS; index += 1) {
      viewers.push(new Viewer(await signUp(), eventId))
    }
    await vi.waitFor(() =>
      viewers.forEach(({ sync }) => expect(sync.getState().status).toBe('live')),
    )
    // 最後一位觀看者從不斷線，只依靠推送
    const unstable = viewers.slice(0, -1)
    const cutting = unstable.map(async (viewer) => {
      for (let count = 1; count <= CUTS_PER_VIEWER; count += 1) {
        await new Promise((resolve) => setTimeout(resolve, 300 + Math.random() * 700))
        viewer.cut()
        await vi.waitFor(() => expect(viewer.reconnections).toBe(count), { timeout: 15_000 })
      }
    })
    await Promise.all([...cutting, ...buyers.map((buyer) => keepBuying(buyer, eventId))])

    const { seats, seq } = await owner.request<SeatSnapshot>('GET', `/events/${eventId}/seats/status`)
    expect(seq).toBeGreaterThan(100)
    expect(seats.some(({ status }) => status === 'held')).toBe(true)
    await vi.waitFor(() => viewers.forEach((viewer) => expect(viewer.seats).toEqual(seats)), {
      timeout: 10_000,
    })
    for (const viewer of viewers) {
      expect(viewer.sync.getState().status).toBe('live')
      // 只在第一次連線與重連後取得一次。更多代表推送有遺漏，只是被前端修復
      expect(viewer.snapshots).toBe(1 + viewer.reconnections)
    }
  })
})
