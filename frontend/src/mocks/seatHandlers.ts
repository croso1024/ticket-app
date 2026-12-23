import { http, HttpResponse, ws, type AnyHandler } from 'msw'

import type { User } from '@/api/types'

import { api, errorResponse } from './http'
import { Rejection, type SeatChange, type TicketingMock } from './ticketing'

const HEARTBEAT_MS = 5000

interface StreamClient {
  eventId: number
  send: (message: object) => void
  close: (code: number) => void
}

/** 座位配置、座位狀態與即時連線的 mock。`drop` 等方法用於重現連線異常。 */
export class SeatStreamMock {
  /** 模擬 worker 停止，事件沒有編號（R5）。 */
  isDelayed = false
  readonly handlers: AnyHandler[]

  private readonly clients = new Set<StreamClient>()
  private isDropping = false

  constructor(mock: TicketingMock, currentUser: () => User | null | Promise<User | null>) {
    const respond = async (id: unknown, read: (user: User, eventId: number) => object) => {
      const user = await currentUser()
      if (!user) return errorResponse(401, 'unauthenticated')
      try {
        return HttpResponse.json(read(user, Number(id)))
      } catch (error) {
        if (error instanceof Rejection) return errorResponse(error.status, error.code, error.details)
        throw error
      }
    }
    const stream = ws.link('*/api/v1/events/:id/seats/stream')
    this.handlers = [
      http.get(api('/events/:id/seats/layout'), ({ params }) =>
        respond(params.id, (user, id) => mock.getLayout(user, id)),
      ),
      http.get(api('/events/:id/seats/status'), ({ params }) =>
        respond(params.id, (user, id) => mock.getSnapshot(user, id)),
      ),
      stream.addEventListener('connection', async ({ client, params }) => {
        const eventId = Number(params.id)
        const entry: StreamClient = {
          eventId,
          send: (message) => client.send(JSON.stringify(message)),
          close: (code) => client.close(code),
        }
        const user = await currentUser()
        if (!user) return entry.close(4401)
        try {
          mock.getEvent(user, eventId)
        } catch {
          return entry.close(4404)
        }
        this.clients.add(entry)
        const heartbeat = setInterval(
          () =>
            entry.send({
              type: 'heartbeat',
              seq: mock.currentSeq(eventId),
              delayed: this.isDelayed,
              sent_at: new Date().toISOString(),
            }),
          HEARTBEAT_MS,
        )
        client.addEventListener('close', () => {
          clearInterval(heartbeat)
          this.clients.delete(entry)
        })
      }),
    ]
    mock.onSeatChange((change) => this.publish(change))
  }

  private publish({ eventId, seq, changes }: SeatChange): void {
    if (this.isDropping || this.isDelayed) return
    this.broadcast({ type: 'seats', from_seq: seq, to_seq: seq, changes }, eventId)
  }

  broadcast(message: object, eventId?: number): void {
    for (const client of this.clients) {
      if (eventId === undefined || client.eventId === eventId) client.send(message)
    }
  }

  /** 執行期間的事件不推送，模擬訊息遺失。 */
  drop(action: () => void): void {
    this.isDropping = true
    action()
    this.isDropping = false
  }

  disconnect(code = 1012): void {
    for (const client of [...this.clients]) client.close(code)
  }

  get connectionCount(): number {
    return this.clients.size
  }
}
