import { bypass, type AnyHandler } from 'msw'
import { setupWorker } from 'msw/browser'

import type { User } from '@/api/types'

import { SeatStreamMock } from './seatHandlers'
import { regularZone, TicketingMock } from './ticketing'
import { eventHandlers, orderHandlers } from './ticketingHandlers'

/** 帳號一律使用真正的 API，因此由後端得知目前的使用者。 */
async function currentUser(): Promise<User | null> {
  const response = await fetch(bypass(new URL('/api/v1/auth/me', window.location.origin)))
  return response.ok ? ((await response.json()) as User) : null
}

const mock = new TicketingMock()
mock.addEvent({ id: 1 }, [
  regularZone('A', 4800, 30, 40),
  regularZone('B', 3800, 30, 50),
  regularZone('C', 1200, 73, 100),
])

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
}

export async function startMocking(setting: string): Promise<void> {
  const handlers = setting.split(',').flatMap((name) => {
    const create = DOMAINS[name.trim()]
    if (create === undefined) {
      throw new Error(`VITE_MOCK 沒有「${name}」，可使用：${Object.keys(DOMAINS).join('、')}`)
    }
    return create()
  })
  await setupWorker(...handlers).start({ onUnhandledFrame: 'bypass' })
}
