import { http, HttpResponse, type JsonBodyType, type RequestHandler } from 'msw'

import type { OrderRequest } from '@/api/orders'
import type { User } from '@/api/types'

import { api, errorResponse } from './http'
import { Rejection, type TicketingMock } from './ticketing'

type CurrentUser = () => User | null | Promise<User | null>

/** 執行一個需要登入的操作，並將拒絕轉為錯誤回應。 */
async function respond(
  currentUser: CurrentUser,
  action: (user: User) => JsonBodyType,
  { status = 200, buyersOnly = false } = {},
) {
  const user = await currentUser()
  if (user === null) return errorResponse(401, 'unauthenticated')
  if (buyersOnly && user.role === 'viewer') return errorResponse(403, 'forbidden')
  try {
    return HttpResponse.json(action(user), { status })
  } catch (error) {
    if (error instanceof Rejection) return errorResponse(error.status, error.code, error.details)
    throw error
  }
}

const serverTime = () => new Date().toISOString()
const idOf = (params: Record<string, string | readonly string[] | undefined>) => Number(params.id)

export function eventHandlers(mock: TicketingMock, currentUser: CurrentUser): RequestHandler[] {
  return [
    http.get(api('/events/:id'), ({ params }) =>
      respond(currentUser, (user) => ({
        ...mock.getEvent(user, idOf(params)),
        server_time: serverTime(),
      })),
    ),
  ]
}

export function orderHandlers(mock: TicketingMock, currentUser: CurrentUser): RequestHandler[] {
  const buyersOnly = true
  return [
    http.post(api('/orders'), async ({ request }) => {
      const body = (await request.json()) as OrderRequest
      let isReplayed = false
      const response = await respond(
        currentUser,
        (user) => {
          const result = mock.createOrder(user, body, request.headers.get('Idempotency-Key'))
          isReplayed = result.replayed
          return result.order as unknown as JsonBodyType
        },
        { status: 201, buyersOnly },
      )
      if (isReplayed) response.headers.set('Idempotency-Replayed', 'true')
      return response
    }),
    http.get(api('/orders'), ({ request }) => {
      const query = new URL(request.url).searchParams
      const eventId = query.get('event_id')
      const start = Number(query.get('cursor') ?? 0)
      const limit = Number(query.get('limit') ?? 20)
      return respond(
        currentUser,
        (user) => {
          const orders = mock.listOrders(user, eventId === null ? null : Number(eventId), query.getAll('status'))
          const next_cursor = start + limit < orders.length ? String(start + limit) : null
          const items = orders.slice(start, start + limit)
          return { items, next_cursor, server_time: serverTime() } as unknown as JsonBodyType
        },
        { buyersOnly },
      )
    }),
    http.get(api('/orders/:id'), ({ params }) =>
      respond(currentUser, (user) => mock.getOrder(user, idOf(params)) as unknown as JsonBodyType, {
        buyersOnly,
      }),
    ),
    http.post(api('/orders/:id/payments'), ({ params }) =>
      respond(currentUser, (user) => mock.startPayment(user, idOf(params)) as unknown as JsonBodyType, {
        status: 202,
        buyersOnly,
      }),
    ),
    http.post(api('/orders/:id/cancel'), ({ params }) =>
      respond(currentUser, (user) => mock.cancelOrder(user, idOf(params)) as unknown as JsonBodyType, {
        buyersOnly,
      }),
    ),
  ]
}
