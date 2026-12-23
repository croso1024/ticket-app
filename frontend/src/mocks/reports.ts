import { http, HttpResponse, type RequestHandler } from 'msw'

import type { EventContent, ExportJob, User } from '@/api/types'

import { api, errorResponse, pageOf, type CurrentUser } from './http'
import { Rejection } from './ticketing'

export interface MockExport extends ExportJob {
  created_by: number
}

/** 使用者看不到的活動為 `null`。 */
type FindEvent = (user: User, id: number) => EventContent | null | Promise<EventContent | null>

const MAX_UNFINISHED = 3
const RETENTION_MS = 24 * 3_600_000

const iso = (time: number) => new Date(time).toISOString()
const isUnfinished = ({ status }: ExportJob) => status === 'pending' || status === 'running'

/**
 * 模擬報表的端點，規則依 docs/API.md「報表」與 DESIGN.md 的 P6、P13、P14。
 *
 * 不包含下載檔案：帶有 `download` 的連結不經過 Service Worker，在瀏覽器中會送往真正的 API 而失敗。
 */
export class ReportsMock {
  readonly jobs: MockExport[] = []
  /** 瀏覽器有、後端沒有的時區。 */
  readonly rejectedTimezones = new Set<string>()
  readonly handlers: RequestHandler[]

  private readonly findEvent: FindEvent
  private nextId = 1

  constructor(currentUser: CurrentUser, findEvent: FindEvent) {
    this.findEvent = findEvent

    /** 執行一個操作。每次都重新檢查報表權限，不只比對建立者。 */
    const respond = async (
      params: Record<string, string | readonly string[] | undefined>,
      action: (user: User, eventId: number, exportId: number) => HttpResponse<any>, // eslint-disable-line @typescript-eslint/no-explicit-any
    ) => {
      const user = await currentUser()
      if (user === null) return errorResponse(401, 'unauthenticated')
      try {
        await this.ensureCanView(user, Number(params.id))
        return action(user, Number(params.id), Number(params.exportId))
      } catch (error) {
        if (error instanceof Rejection) return errorResponse(error.status, error.code, error.details)
        throw error
      }
    }

    this.handlers = [
      http.post(api('/events/:id/exports'), async ({ params, request }) => {
        const { timezone } = (await request.json()) as { timezone: string }
        // 欄位格式先於活動的權限檢查
        if ((await currentUser()) !== null && !this.isTimezone(timezone)) {
          return errorResponse(422, 'validation_failed', {
            fields: [{ field: 'timezone', message: '必須是 IANA 時區名稱，例如 Asia/Taipei' }],
          })
        }
        return respond(params, (user, eventId) => {
          const { job, isNew } = this.create(user, eventId, timezone)
          return HttpResponse.json(contentOf(job), { status: isNew ? 202 : 200 })
        })
      }),
      http.get(api('/events/:id/exports'), ({ params, request }) =>
        respond(params, (user, eventId) =>
          HttpResponse.json(
            pageOf(
              this.visibleJobs(user, eventId)
                .sort((a, b) => b.id - a.id)
                .map(contentOf),
              new URL(request.url).searchParams,
            ),
          ),
        ),
      ),
      http.get(api('/events/:id/exports/:exportId'), ({ params }) =>
        respond(params, (user, eventId, exportId) =>
          HttpResponse.json(contentOf(this.visibleJob(user, eventId, exportId))),
        ),
      ),
      http.delete(api('/events/:id/exports/:exportId'), ({ params }) =>
        respond(params, (user, eventId, exportId) => {
          this.remove(this.visibleJob(user, eventId, exportId).id)
          return new HttpResponse(null, { status: 204 })
        }),
      ),
    ]
  }

  addJob(fields: Partial<MockExport> = {}): MockExport {
    const job: MockExport = {
      id: this.nextId++,
      event_id: 1,
      created_by: 1,
      timezone: 'Asia/Taipei',
      status: 'pending',
      total_rows: null,
      processed_rows: 0,
      failure_reason: null,
      created_at: iso(Date.now()),
      started_at: null,
      finished_at: null,
      expires_at: null,
      ...fields,
    }
    this.jobs.push(job)
    return job
  }

  finish(job: MockExport, rows = job.total_rows ?? 0): void {
    Object.assign(job, {
      status: 'succeeded',
      total_rows: rows,
      processed_rows: rows,
      finished_at: iso(Date.now()),
      expires_at: iso(Date.now() + RETENTION_MS),
    })
  }

  remove(id: number): void {
    const index = this.jobs.findIndex((job) => job.id === id)
    if (index >= 0) this.jobs.splice(index, 1)
  }

  /** 前進一小步，只供瀏覽器使用。與後端相同，一次只執行一個，其餘依建立的順序等待。 */
  advance(): void {
    const job = this.jobs.find(({ status }) => status === 'running') ?? this.jobs.find(isUnfinished)
    if (job === undefined) return
    if (job.status === 'pending') {
      Object.assign(job, { status: 'running', started_at: iso(Date.now()) })
    } else if (job.total_rows === null) {
      job.total_rows = 50_000
    } else if (job.processed_rows < job.total_rows) {
      job.processed_rows += 1000
    } else if (Math.random() < 0.1) {
      this.finish(job)
    }
  }

  private create(user: User, eventId: number, timezone: string): { job: MockExport; isNew: boolean } {
    const unfinished = this.jobs.filter((job) => job.created_by === user.id && isUnfinished(job))
    const same = unfinished.find((job) => job.event_id === eventId && job.timezone === timezone)
    if (same) return { job: same, isNew: false }
    if (unfinished.length >= MAX_UNFINISHED) {
      throw new Rejection(429, 'too_many_exports', { limit: MAX_UNFINISHED })
    }
    return { job: this.addJob({ event_id: eventId, timezone, created_by: user.id }), isNew: true }
  }

  private visibleJobs(user: User, eventId: number): MockExport[] {
    return this.jobs.filter(
      (job) => job.event_id === eventId && (user.role === 'admin' || job.created_by === user.id),
    )
  }

  private visibleJob(user: User, eventId: number, exportId: number): MockExport {
    const job = this.visibleJobs(user, eventId).find(({ id }) => id === exportId)
    if (job === undefined) throw new Rejection(404, 'not_found')
    return job
  }

  /** 不使用前端的權限判斷，否則兩邊會一起出錯。 */
  private async ensureCanView(user: User, eventId: number): Promise<void> {
    const event = await this.findEvent(user, eventId)
    const isManager =
      user.role === 'admin' || (user.role === 'user' && event?.created_by === user.id)
    if (event === null || (event.status === 'draft' && !isManager)) {
      throw new Rejection(404, 'not_found')
    }
    if (!isManager && user.role !== 'viewer') throw new Rejection(403, 'forbidden')
  }

  private isTimezone(value: string): boolean {
    if (this.rejectedTimezones.has(value)) return false
    try {
      return Boolean(new Intl.DateTimeFormat('en', { timeZone: value }))
    } catch {
      return false
    }
  }
}

const contentOf = ({ created_by, ...job }: MockExport): ExportJob => job
