import { http, type RequestHandler } from 'msw'

import type { UserChanges } from '@/api/admin'
import type { LogEntry, ManagedUser } from '@/api/types'

import { MOCK_USERS } from './auth'
import { api, errorResponse, pageOf, respondToAdmin, type CurrentUser } from './http'

const REQUEST_ID = /^[A-Za-z0-9-]{1,64}$/

/** 模擬使用者管理與日誌查詢。只在記憶體內，不影響真正的帳號。 */
export class AdminMock {
  readonly users: ManagedUser[] = Object.values(MOCK_USERS).map((user) => ({
    ...user,
    is_active: true,
    created_at: new Date(Date.now() - user.id * 86_400_000).toISOString(),
  }))
  readonly logs: LogEntry[] = []
  readonly handlers: RequestHandler[]

  constructor(currentUser: CurrentUser) {
    this.handlers = [
      http.get(api('/admin/users'), ({ request }) => {
        const query = new URL(request.url).searchParams
        const isActive = query.get('is_active')
        return respondToAdmin(currentUser, () =>
          pageOf(
            this.users
              .filter(
                (user) =>
                  user.email.toLowerCase().includes((query.get('q') ?? '').toLowerCase()) &&
                  (query.get('role') ?? user.role) === user.role &&
                  (isActive ?? String(user.is_active)) === String(user.is_active),
              )
              .sort((a, b) => b.created_at.localeCompare(a.created_at) || b.id - a.id),
            query,
          ),
        )
      }),
      http.patch(api('/admin/users/:id'), async ({ params, request }) => {
        const changes = (await request.json()) as UserChanges
        return respondToAdmin(currentUser, (operator) => {
          const user = this.users.find(({ id }) => id === Number(params.id))
          if (user?.id === operator.id) return errorResponse(403, 'cannot_modify_self')
          return user ? Object.assign(user, changes) : errorResponse(404, 'not_found')
        })
      }),
      http.get(api('/admin/logs'), ({ request }) => {
        const query = new URL(request.url).searchParams
        const requestId = (query.get('request_id') ?? '').trim()
        return respondToAdmin(currentUser, () =>
          REQUEST_ID.test(requestId)
            ? pageOf(
                this.logs.filter((entry) =>
                  [entry.request_id, entry.parent_request_id].includes(requestId),
                ),
                query,
                100,
              )
            : errorResponse(422, 'validation_failed', {
                fields: [{ field: 'request_id', message: '格式不正確' }],
              }),
        )
      }),
    ]
  }
}
