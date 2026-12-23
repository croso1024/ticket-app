import { http, HttpResponse, type JsonBodyType, type RequestHandler } from 'msw'

import type { OrderRequest } from '@/api/orders'
import type { EventContent, OrderStatus, User } from '@/api/types'

import { api, errorResponse, pageOf, type CurrentUser } from './http'
import { Rejection, type TicketingMock } from './ticketing'

/** 執行一個需要登入的操作，並將拒絕轉為錯誤回應。 */
async function respond(
  currentUser: CurrentUser,
  action: (user: User) => JsonBodyType,
  { status = 200, exceptViewer = false } = {},
) {
  const user = await currentUser()
  if (user === null) return errorResponse(401, 'unauthenticated')
  if (exceptViewer && user.role === 'viewer') return errorResponse(403, 'forbidden')
  try {
    const content = action(user)
    return status === 204
      ? new HttpResponse<any>(null, { status }) // eslint-disable-line @typescript-eslint/no-explicit-any
      : HttpResponse.json(content, { status })
  } catch (error) {
    if (error instanceof Rejection) return errorResponse(error.status, error.code, error.details)
    throw error
  }
}

const serverTime = () => new Date().toISOString()

const page = (items: object[], query: URLSearchParams) =>
  ({ ...pageOf(items, query), server_time: serverTime() }) as unknown as JsonBodyType

const idOf = (params: Record<string, string | readonly string[] | undefined>) => Number(params.id)

/** 單一活動的回應。 */
const withServerTime = (event: EventContent) =>
  ({ ...event, server_time: serverTime() }) as unknown as JsonBodyType

const readBody = async (request: Request) => (await request.json()) as Record<string, unknown>

export function eventHandlers(mock: TicketingMock, currentUser: CurrentUser): RequestHandler[] {
  // 建立與管理活動不開放給 Viewer，在檢查內容之前就會拒絕
  const exceptViewer = true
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
              event.title.toLowerCase().includes((query.get('q') ?? '').toLowerCase()) &&
              [null, event.category].includes(query.get('category')) &&
              (query.get('status') ?? event.status) === event.status &&
              (query.get('mine') !== 'true' || event.created_by === user.id),
          )
          .sort((a, b) => direction * (a[field].localeCompare(b[field]) || a.id - b.id))
        return page(events, query)
      })
    }),
    http.post(api('/admin/events/:id/end-sale'), ({ params }) =>
      respond(currentUser, (user) => {
        if (user.role !== 'admin') throw new Rejection(403, 'forbidden')
        return withServerTime(mock.endSale(idOf(params)))
      }),
    ),
    http.get(api('/events/:id'), ({ params }) =>
      respond(currentUser, (user) => withServerTime(mock.getEvent(user, idOf(params)))),
    ),
    http.post(api('/events'), async ({ request }) => {
      const body = await readBody(request)
      return respond(currentUser, (user) => withServerTime(mock.createEvent(user, body)), {
        status: 201,
        exceptViewer,
      })
    }),
    http.patch(api('/events/:id'), async ({ params, request }) => {
      const body = await readBody(request)
      return respond(
        currentUser,
        (user) => withServerTime(mock.updateEvent(user, idOf(params), body)),
        { exceptViewer },
      )
    }),
    http.post(api('/events/:id/publish'), async ({ params, request }) => {
      const { version } = await readBody(request)
      return respond(
        currentUser,
        (user) => withServerTime(mock.publishEvent(user, idOf(params), version)),
        { exceptViewer },
      )
    }),
    http.delete(api('/events/:id'), ({ params }) =>
      respond(
        currentUser,
        (user) => {
          mock.deleteEvent(user, idOf(params))
          return null
        },
        { status: 204, exceptViewer },
      ),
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
  const exceptViewer = true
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
        { status: 201, exceptViewer },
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
        { exceptViewer },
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
        exceptViewer,
      }),
    ),
    http.post(api('/orders/:id/payments'), ({ params }) =>
      respond(currentUser, (user) => mock.startPayment(user, idOf(params)) as unknown as JsonBodyType, {
        status: 202,
        exceptViewer,
      }),
    ),
    http.post(api('/orders/:id/cancel'), ({ params }) =>
      respond(currentUser, (user) => mock.cancelOrder(user, idOf(params)) as unknown as JsonBodyType, {
        exceptViewer,
      }),
    ),
  ]
}
