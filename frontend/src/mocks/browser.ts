import { bypass, type AnyHandler } from 'msw'
import { setupWorker } from 'msw/browser'

import type { EventContent, User } from '@/api/types'

import { AdminMock } from './admin'
import { ImportsMock } from './imports'
import { MonitoringMock } from './monitoring'
import { ReportsMock } from './reports'
import { SeatStreamMock } from './seatHandlers'
import { regularZone, TicketingMock } from './ticketing'
import { eventHandlers, orderHandlers } from './ticketingHandlers'

/** 帳號一律使用真正的 API，因此由後端得知目前的使用者。 */
async function currentUser(): Promise<User | null> {
  const response = await fetch(bypass(new URL('/api/v1/auth/me', window.location.origin)))
  return response.ok ? ((await response.json()) as User) : null
}

/** 不使用 bypass：同時指定 `events` 時，活動也必須來自 mock。 */
async function findEvent(_: User, id: number): Promise<EventContent | null> {
  const response = await fetch(`/api/v1/events/${id}`)
  return response.ok ? ((await response.json()) as EventContent) : null
}

const mock = new TicketingMock()
mock.addEvent({ id: 1 }, [
  regularZone('A', 4800, 30, 40),
  regularZone('B', 3800, 30, 50),
  regularZone('C', 1200, 73, 100),
])
// 排與號不規則的活動：較短的排、不連續的號碼、文字的排名
mock.addEvent({ id: 2, title: '小劇場：不規則的座位', category: '戲劇' }, [
  {
    zone_code: 'VIP',
    price: 2000,
    rows: [
      { row_label: 'AA', seat_numbers: [5, 6, 7, 8] },
      { row_label: 'BB', seat_numbers: [1, 2, 3, 5, 6, 7, 8, 10, 11, 12] },
    ],
  },
  {
    zone_code: '二樓看台',
    price: 800,
    rows: Array.from({ length: 5 }, (_, row) => ({
      row_label: String(row + 1),
      seat_numbers: Array.from({ length: 20 - row * 2 }, (_, i) => row * 100 + i + 1),
    })),
  },
])
const inMinutes = (minutes: number) => new Date(Date.now() + minutes * 60_000).toISOString()
mock.addEvent({ id: 3, title: '一分鐘後開賣', sale_starts_at: inMinutes(1) }, [regularZone('A', 500, 10, 20)])

/** 每 200 毫秒有數個座位改變，並釋放逾時的訂單。 */
function simulateOtherBuyers(): void {
  mock.changeSeats(1, (seats) =>
    seats.filter(() => Math.random() < 0.35).map((seat) => [seat, Math.random() < 0.8 ? 'sold' : 'held']),
  )
  setInterval(() => {
    mock.releaseExpired()
    mock.changeSeats(1, (seats) =>
      Array.from({ length: 5 }, () => seats[Math.floor(Math.random() * seats.length)])
        .filter((seat) => seat !== undefined)
        .filter((seat) => seat.orderId === null && seat.status !== 'sold')
        .map((seat) => [seat, seat.status === 'available' ? 'held' : Math.random() < 0.6 ? 'available' : 'sold']),
    )
  }, 200)
}

/** 避免將模擬的結果誤認為已經串接。 */
function showBadge(setting: string): void {
  const badge = document.createElement('div')
  badge.textContent = `模擬資料：${setting}`
  badge.style.cssText =
    'position:fixed;left:12px;bottom:12px;z-index:9999;padding:4px 10px;border-radius:4px;background:#9A5200;color:#fff;pointer-events:none'
  document.body.append(badge)
}

/** 各領域的 mock。後端完成後，由 VITE_MOCK 移除對應的名稱即可改用真正的 API。 */
const DOMAINS: Record<string, () => AnyHandler[]> = {
  events: () => eventHandlers(mock, currentUser),
  orders: () => orderHandlers(mock, currentUser),
  seats: () => {
    const stream = new SeatStreamMock(mock, currentUser)
    simulateOtherBuyers()
    // 在瀏覽器的 console 操作，用於重現連線異常，例如 mockSeats.disconnect()
    Object.assign(window, { mockSeats: stream, mockTicketing: mock })
    return stream.handlers
  },
  // 座位寫入 mock 的活動，因此必須同時指定 `events`
  imports: () => {
    const imports = new ImportsMock(currentUser, mock)
    setInterval(() => imports.advance(), 500)
    // 在瀏覽器的 console 重現特定的狀態，例如 mockImports.addJob({ event_id: 4, status: 'running', phase: 'validating' })
    Object.assign(window, { mockImports: imports })
    return imports.handlers
  },
  admin: () => new AdminMock(currentUser).handlers,
  monitoring: () => {
    const monitoring = new MonitoringMock(currentUser)
    monitoring.scene = 'alert'
    // 在瀏覽器的 console 切換畫面，例如 mockMonitoring.scene = 'stale'
    Object.assign(window, { mockMonitoring: monitoring })
    return monitoring.handlers
  },
  reports: () => {
    const reports = new ReportsMock(currentUser, findEvent)
    setInterval(() => reports.advance(), 200)
    // 在瀏覽器的 console 修改內容，例如 mockReports.jobs[0].expires_at = new Date().toISOString()
    Object.assign(window, { mockReports: reports })
    return reports.handlers
  },
}

export async function startMocking(setting: string): Promise<void> {
  const handlers = setting.split(',').flatMap((name) => {
    const create = DOMAINS[name.trim()]
    if (create === undefined) {
      throw new Error(`VITE_MOCK 沒有「${name}」，可使用：${Object.keys(DOMAINS).join('、')}`)
    }
    return create()
  })
  showBadge(setting)
  await setupWorker(...handlers).start({ onUnhandledFrame: 'bypass' })
}
