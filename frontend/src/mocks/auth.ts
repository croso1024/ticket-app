import { http, HttpResponse, type RequestHandler } from 'msw'

import type { Credentials } from '@/api/auth'
import type { User } from '@/api/types'

import { api, errorResponse } from './http'

export const MOCK_USERS = {
  admin: { id: 1, email: 'admin@example.com', role: 'admin' },
  user: { id: 2, email: 'user@example.com', role: 'user' },
  viewer: { id: 3, email: 'viewer@example.com', role: 'viewer' },
} as const satisfies Record<string, User>

/** 帳號的 mock 只供測試使用；瀏覽器一律使用真正的 API。密碼為 `<角色>-password`。 */
export class AuthMock {
  current: User | null = null

  readonly handlers: RequestHandler[] = [
    http.get(api('/auth/me'), () =>
      this.current ? HttpResponse.json(this.current) : errorResponse(401, 'unauthenticated'),
    ),
    http.post(api('/auth/login'), async ({ request }) => {
      const { email, password } = (await request.json()) as Credentials
      const user = Object.values(MOCK_USERS).find((item) => item.email === email)
      if (!user || password !== `${user.role}-password`) {
        return errorResponse(401, 'invalid_credentials')
      }
      this.current = user
      return HttpResponse.json(user)
    }),
    http.post(api('/auth/logout'), () => {
      if (!this.current) return errorResponse(401, 'unauthenticated')
      this.current = null
      return new HttpResponse(null, { status: 204 })
    }),
  ]
}
