import { bypass, type RequestHandler } from 'msw'
import { setupWorker } from 'msw/browser'

import type { User } from '@/api/types'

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

/** 各領域的 mock。後端完成後，由 VITE_MOCK 移除對應的名稱即可改用真正的 API。 */
const DOMAINS: Record<string, () => RequestHandler[]> = {
  events: () => eventHandlers(mock, currentUser),
  orders: () => orderHandlers(mock, currentUser),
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
