import { http, HttpResponse, type JsonBodyType, type RequestHandler } from 'msw'

import type { OrderRequest } from '@/api/orders'
import type { OrderStatus, User } from '@/api/types'

import { api, errorResponse, pageOf, type CurrentUser } from './http'
import { Rejection, type TicketingMock } from './ticketing'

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

const page = (items: object[], query: URLSearchParams) =>
  ({ ...pageOf(items, query), server_time: serverTime() }) as unknown as JsonBodyType

const idOf = (params: Record<string, string | readonly string[] | undefined>) => Number(params.id)

export function eventHandlers(mock: TicketingMock, currentUser: CurrentUser): RequestHandler[] {
  return [
    http.get(api('/events'), ({ request }) => {
      const query = new URL(request.url).searchParams
      const sort = query.get('sort') ?? '-created_at'
      const field = sort.replace('-', '') as 'created_at' | 'sale_starts_at'
      const direction = sort.startsWith('-') ? -1 : 1
      return respond(currentUser, (user) => {
        const events = mock
          .listEvents(user)
          .filter(
            (event) =>
              event.title.includes(query.get('q') ?? '') &&
              [null, event.category].includes(query.get('category')),
          )
          .sort((a, b) => direction * (a[field].localeCompare(b[field]) || a.id - b.id))
        return page(events, query)
      })
    }),
    http.post(api('/admin/events/:id/end-sale'), ({ params }) =>
      respond(currentUser, (user) => {
        if (user.role !== 'admin') throw new Rejection(403, 'forbidden')
        return { ...mock.endSale(idOf(params)), server_time: serverTime() } as unknown as JsonBodyType
      }),
    ),
    http.get(api('/events/:id'), ({ params }) =>
      respond(currentUser, (user) => ({
        ...mock.getEvent(user, idOf(params)),
        server_time: serverTime(),
      })),
    ),
  ]
}

const ORDER_STATUSES: OrderStatus[] = [
  'pending_payment',
  'payment_processing',
  'paid',
  'cancelled',
  'expired',
]

/** 訂單列表的篩選，不合法時與後端相同，回覆 `validation_failed`。 */
function orderFilter(query: URLSearchParams) {
  const fields: { field: string; message: string }[] = []
  const readId = (field: string) => {
    const value = query.get(field)
    if (value === null) return null
    if (!/^\d+$/.test(value) || BigInt(value) < 1n || BigInt(value) >= 2n ** 63n) {
      fields.push({ field, message: '格式不正確' })
    }
    return Number(value)
  }
  const eventId = readId('event_id')
  const userId = readId('user_id')
  const statuses = query.getAll('status')
  statuses.forEach((status, index) => {
    if (!ORDER_STATUSES.some((item) => item === status)) {
      fields.push({ field: `status.${index}`, message: '格式不正確' })
    }
  })
  if (fields.length > 0) throw new Rejection(422, 'validation_failed', { fields })
  return { eventId, userId, statuses }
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
      return respond(
        currentUser,
        (user) => {
          const { eventId, statuses } = orderFilter(query)
          return page(mock.listOrders(user, eventId, statuses), query)
        },
        { buyersOnly },
      )
    }),
    http.get(api('/admin/orders'), ({ request }) => {
      const query = new URL(request.url).searchParams
      return respond(currentUser, (user) => {
        if (user.role !== 'admin') throw new Rejection(403, 'forbidden')
        const { eventId, userId, statuses } = orderFilter(query)
        return page(mock.listAllOrders(userId, eventId, statuses), query)
      })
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
