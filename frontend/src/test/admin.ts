import type { LogEntry } from '@/api/types'
import { AdminMock } from '@/mocks/admin'
import { AuthMock, MOCK_USERS } from '@/mocks/auth'

import { server } from './server'

/** 使用者為 `MOCK_USERS` 的三個帳號，由新到舊為 admin、user、viewer。預設以 Admin 登入。 */
export function startAdmin(role: keyof typeof MOCK_USERS = 'admin') {
  const auth = new AuthMock()
  auth.current = MOCK_USERS[role]
  const mock = new AdminMock(() => auth.current)
  server.use(...auth.handlers, ...mock.handlers)
  return { auth, mock }
}

export const logEntry = (fields: Partial<LogEntry>): LogEntry => ({
  logged_at: new Date(2020, 11, 24, 12, 0, 5, 7).toISOString(),
  service: 'api',
  instance_id: 'api-1',
  request_id: 'abc-123',
  parent_request_id: null,
  level: 'info',
  event: 'http_request',
  payload: {},
  ...fields,
})
