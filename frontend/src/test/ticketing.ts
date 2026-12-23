import type { SeatStatus, User } from '@/api/types'
import { AuthMock, MOCK_USERS } from '@/mocks/auth'
import { ImportsMock } from '@/mocks/imports'
import { SeatStreamMock } from '@/mocks/seatHandlers'
import { regularZone, TicketingMock } from '@/mocks/ticketing'
import { eventHandlers, orderHandlers } from '@/mocks/ticketingHandlers'

import { server } from './server'

/** 活動 1：A 區 2 排、每排 5 個座位，B 區 1 排、3 個座位。預設以 User 登入。 */
export function startTicketing(role: keyof typeof MOCK_USERS = 'user') {
  const auth = new AuthMock()
  auth.current = MOCK_USERS[role]
  const mock = new TicketingMock()
  mock.paymentDelayMs = 50
  mock.refundDelayMs = 50
  mock.addEvent({ id: 1 }, [regularZone('A', 4800, 2, 5), regularZone('B', 3010, 1, 3)])
  const currentUser = () => auth.current
  const stream = new SeatStreamMock(mock, currentUser)
  const imports = new ImportsMock(currentUser, mock)
  server.use(
    ...stream.handlers,
    ...imports.handlers,
    ...auth.handlers,
    ...eventHandlers(mock, currentUser),
    ...orderHandlers(mock, currentUser),
  )
  return { auth, mock, stream, imports }
}

let keyCount = 0

/** 不經由畫面建立訂單。 */
export function placeOrder(mock: TicketingMock, quantity = 2, zone_code = 'A', user: User = MOCK_USERS.user) {
  return mock.createOrder(user, { event_id: 1, zone_code, quantity }, `setup-${++keyCount}`).order
}

export const fromNow = (seconds: number) => new Date(Date.now() + seconds * 1000).toISOString()

/** 測試活動的座位編號：A 區為 1～10，B 區為 11～13。 */
export const takeSeats = (mock: TicketingMock, ids: number[], status: SeatStatus = 'held') =>
  mock.changeSeats(1, (seats) => seats.filter(({ seat_id }) => ids.includes(seat_id)).map((seat) => [seat, status]))
