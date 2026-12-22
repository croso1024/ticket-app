import { AuthMock, MOCK_USERS } from '@/mocks/auth'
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
  server.use(
    ...auth.handlers,
    ...eventHandlers(mock, currentUser),
    ...orderHandlers(mock, currentUser),
  )
  return { auth, mock }
}

let keyCount = 0

/** 不經由畫面建立訂單。 */
export function placeOrder(mock: TicketingMock, quantity = 2, zone_code = 'A', user = MOCK_USERS.user) {
  return mock.createOrder(user, { event_id: 1, zone_code, quantity }, `setup-${++keyCount}`).order
}

export const fromNow = (seconds: number) => new Date(Date.now() + seconds * 1000).toISOString()
