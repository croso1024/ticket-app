import type { MOCK_USERS } from '@/mocks/auth'
import { ReportsMock } from '@/mocks/reports'
import { Rejection } from '@/mocks/ticketing'

import { server } from './server'
import { startTicketing } from './ticketing'

/** 活動 1 由 Admin 建立且已發布。沒有任何匯出，也不會自行前進。 */
export function startReports(role: keyof typeof MOCK_USERS = 'admin') {
  const { auth, mock: ticketing } = startTicketing(role)
  const mock = new ReportsMock(
    () => auth.current,
    (user, id) => {
      try {
        return ticketing.getEvent(user, id)
      } catch (error) {
        if (error instanceof Rejection) return null
        throw error
      }
    },
  )
  server.use(...mock.handlers)
  return { auth, mock, ticketing }
}
