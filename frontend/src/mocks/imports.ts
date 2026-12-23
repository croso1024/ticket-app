import { http, HttpResponse, type JsonBodyType, type RequestHandler } from 'msw'

import type { ImportJob, ImportMode, ImportRowError, User } from '@/api/types'

import { api, errorResponse, pageOf, type CurrentUser } from './http'
import { Rejection, type TicketingMock } from './ticketing'

const MAX_FILE_BYTES = 20 * 1024 * 1024
const MAX_ROWS = 100_000
const MODES: unknown[] = ['all_or_nothing', 'skip_invalid']

export interface MockImport extends ImportJob {
  /** 格式與內容，兩者都相同才是相同的檔案（I16）。 */
  file: { format: string; content: string }
}

interface Seat {
  zone_code: string
  row_label: string
  seat_number: number
}

interface Outcome {
  total_rows: number | null
  seats: Seat[]
  errors: ImportRowError[]
  failure_reason: ImportJob['failure_reason']
}

const iso = (time: number) => new Date(time).toISOString()
const isUnfinished = ({ status }: ImportJob) => status === 'pending' || status === 'running'
const keyOf = ({ zone_code, row_label, seat_number }: Seat) =>
  JSON.stringify([zone_code, row_label, seat_number])

/**
 * 模擬座位匯入的端點，規則與判斷順序依 docs/API.md「匯入 job」。活動與座位存放在 `TicketingMock`。
 *
 * job 不會自行前進，由 `run` 或 `advance` 執行。解析只支援沒有引號的 CSV。
 *
 * 不包含下載錯誤報告：帶有 `download` 的連結不經過 Service Worker，在瀏覽器中會送往真正的 API 而失敗。
 */
export class ImportsMock {
  /** 由舊到新。 */
  readonly jobs: MockImport[] = []
  readonly handlers: RequestHandler[]

  private readonly ticketing: TicketingMock
  private nextId = 1

  constructor(currentUser: CurrentUser, ticketing: TicketingMock) {
    this.ticketing = ticketing

    const respond = async (
      action: (user: User) => HttpResponse<JsonBodyType> | Promise<HttpResponse<JsonBodyType>>,
    ) => {
      const user = await currentUser()
      if (user === null) return errorResponse(401, 'unauthenticated')
      if (user.role === 'viewer') return errorResponse(403, 'forbidden')
      try {
        return await action(user)
      } catch (error) {
        if (error instanceof Rejection) return errorResponse(error.status, error.code, error.details)
        throw error
      }
    }

    this.handlers = [
      http.post(api('/events/:id/imports'), ({ params, request }) =>
        respond(async (user) => {
          const upload = await readUpload(request)
          const { job, isNew } = this.create(user, Number(params.id), upload)
          return HttpResponse.json(contentOf(job), { status: isNew ? 202 : 200 })
        }),
      ),
      http.get(api('/events/:id/imports'), ({ params, request }) =>
        respond((user) => {
          this.managedEvent(user, Number(params.id))
          const jobs = this.jobs
            .filter((job) => job.event_id === Number(params.id))
            .toReversed()
            .map(({ errors: _, ...job }) => contentOf(job))
          return HttpResponse.json(pageOf(jobs, new URL(request.url).searchParams))
        }),
      ),
      http.get(api('/events/:id/imports/:importId'), ({ params }) =>
        respond((user) => {
          this.managedEvent(user, Number(params.id))
          const job = this.jobs.find(
            ({ id, event_id }) => id === Number(params.importId) && event_id === Number(params.id),
          )
          if (job === undefined) throw new Rejection(404, 'not_found')
          return HttpResponse.json(contentOf(job))
        }),
      ),
    ]
  }

  /** 直接加入一個 job，用於重現特定的狀態。 */
  addJob(fields: Partial<MockImport> = {}): MockImport {
    const job: MockImport = {
      id: this.nextId++,
      event_id: 1,
      file_name: 'seats.csv',
      mode: 'all_or_nothing',
      status: 'pending',
      phase: null,
      total_rows: null,
      processed_rows: 0,
      imported_count: 0,
      error_count: 0,
      errors: [],
      failure_reason: null,
      created_at: iso(Date.now()),
      started_at: null,
      finished_at: null,
      file: { format: 'csv', content: `job ${this.nextId}` },
      ...fields,
    }
    this.jobs.push(job)
    if (isUnfinished(job)) this.ticketing.activeImports.set(job.event_id, job.id)
    return job
  }

  /** 依檔案的內容執行到結束，並寫入座位。 */
  run(job: MockImport): void {
    const { total_rows, seats, errors, failure_reason } = this.check(job)
    for (const { zone_code, row_label, seat_number } of seats) {
      this.ticketing.importSeats(job.event_id, {
        zone_code,
        rows: [{ row_label, seat_numbers: [seat_number] }],
      })
    }
    this.finish(job, {
      status: failure_reason ? 'failed' : 'succeeded',
      total_rows,
      processed_rows: total_rows ?? 0,
      imported_count: seats.length,
      error_count: errors.length,
      errors: errors.slice(0, 100),
      failure_reason,
    })
  }

  /** 以指定的結果結束，不寫入座位。 */
  finish(job: MockImport, fields: Partial<ImportJob>): void {
    Object.assign(job, { phase: null, finished_at: iso(Date.now()), ...fields })
    this.ticketing.activeImports.delete(job.event_id)
  }

  /** 前進一小步，只供瀏覽器使用。 */
  advance(): void {
    const job = this.jobs.find(isUnfinished)
    if (job === undefined) return
    const { total_rows, seats } = this.check(job)
    const step = Math.max(1, Math.ceil((total_rows ?? 0) / 10))
    if (job.status === 'pending') {
      Object.assign(job, { status: 'running', phase: 'validating', started_at: iso(Date.now()) })
    } else if (job.phase === 'validating' && job.processed_rows < (total_rows ?? 0)) {
      job.processed_rows += step
    } else if (job.phase === 'validating' && seats.length > 0) {
      Object.assign(job, { phase: 'writing', processed_rows: 0, total_rows })
    } else if (job.phase === 'writing' && job.processed_rows + step < seats.length) {
      job.processed_rows += step
    } else {
      this.run(job)
    }
  }

  private create(user: User, eventId: number, { mode, name, file }: ParsedUpload) {
    const event = this.managedEvent(user, eventId)
    const same = this.jobs
      .filter(
        (job) =>
          job.event_id === eventId &&
          job.file.format === file.format &&
          job.file.content === file.content &&
          job.failure_reason !== 'internal_error' &&
          (job.mode === mode || isUnfinished(job) || job.imported_count > 0),
      )
      .sort((a, b) => Number(b.mode === mode) - Number(a.mode === mode) || b.id - a.id)[0]
    if (same) return { job: same, isNew: false }
    if (event.status !== 'draft') throw new Rejection(409, 'event_already_published')
    const import_id = this.ticketing.activeImports.get(eventId)
    if (import_id !== undefined) throw new Rejection(409, 'import_in_progress', { import_id })
    return { job: this.addJob({ event_id: eventId, file_name: name, mode, file }), isNew: true }
  }

  /** 不使用前端的權限判斷，否則兩邊會一起出錯。 */
  private managedEvent(user: User, eventId: number) {
    const event = this.ticketing.getEvent(user, eventId)
    if (user.role !== 'admin' && event.created_by !== user.id) throw new Rejection(403, 'forbidden')
    return event
  }

  /** 一列有多種錯誤時只記錄第一種，順序見 I20。 */
  private check({ event_id, file, mode }: MockImport): Outcome {
    const failed = (failure_reason: ImportJob['failure_reason']): Outcome => ({
      total_rows: null,
      seats: [],
      errors: [],
      failure_reason,
    })
    const rows = readRows(file)
    if (rows === null || rows.length === 0) return failed('invalid_file')
    if (rows.length > MAX_ROWS) return failed('too_many_rows')

    const event = this.ticketing.findEvent(event_id)
    const zones = new Set(event.zones.map(({ zone_code }) => zone_code))
    const existing = new Set(event.seats.map(keyOf))
    const errors: ImportRowError[] = []
    const valid: { row: number; seat: Seat }[] = []
    for (const { row, record } of rows) {
      const result = checkRow(record, zones)
      if ('reason' in result) errors.push({ row, ...result })
      else valid.push({ row, seat: result })
    }
    // 重複的列全部視為錯誤，包含第一次出現的列（I9）
    const rowsOf = new Map<string, number[]>()
    for (const { row, seat } of valid) {
      rowsOf.set(keyOf(seat), [...(rowsOf.get(keyOf(seat)) ?? []), row])
    }
    const seats: Seat[] = []
    for (const { row, seat } of valid) {
      const other = rowsOf.get(keyOf(seat))?.find((item) => item !== row)
      if (other !== undefined) {
        errors.push({ row, reason: 'duplicate_in_file', message: `座位與第 ${other} 列重複` })
      } else if (existing.has(keyOf(seat))) {
        errors.push({ row, reason: 'existing_seat', message: '座位已存在' })
      } else seats.push(seat)
    }
    errors.sort((a, b) => a.row - b.row)
    const isRejected = errors.length > 0 && mode === 'all_or_nothing'
    return {
      total_rows: rows.length,
      seats: isRejected ? [] : seats,
      errors,
      failure_reason: isRejected ? 'invalid_rows' : null,
    }
  }
}

const contentOf = <T extends { file: unknown }>({ file: _, ...job }: T) =>
  job as unknown as JsonBodyType

interface ParsedUpload {
  mode: ImportMode
  name: string
  file: MockImport['file']
}

/** 欄位格式先於活動的檢查，檔案大小最後才檢查。 */
async function readUpload(request: Request): Promise<ParsedUpload> {
  const reject = (field: string, message: string) =>
    new Rejection(422, 'validation_failed', { fields: [{ field, message }] })
  const form = await request.formData()
  const file = form.get('file')
  const mode = form.get('mode') ?? 'all_or_nothing'
  if (file === null) throw reject('file', '此欄位為必填')
  if (typeof file === 'string') throw reject('file', '必須是檔案')
  if (!MODES.includes(mode)) throw reject('mode', '必須是 all_or_nothing 或 skip_invalid 其中之一')
  const name = file.name.trim()
  if (name.length > 255) throw reject('file', '檔名不可包含控制字元，且最多 255 個字元')
  const format = /.\.(csv|json)$/i.exec(name)?.[1]?.toLowerCase()
  if (format === undefined) throw reject('file', '副檔名必須是 .csv 或 .json')
  if (file.size > MAX_FILE_BYTES) {
    throw new Rejection(413, 'file_too_large', { max_bytes: MAX_FILE_BYTES })
  }
  return { mode: mode as ImportMode, name, file: { format, content: await file.text() } }
}

type Row = { row: number; record: Record<string, unknown> }

const COLUMNS = ['zone_code', 'row_label', 'seat_number'] as const

/** 列號的規則見 I12。無法解析時為 `null`。 */
function readRows({ format, content }: MockImport['file']): Row[] | null {
  if (format === 'json') {
    try {
      const items: unknown = JSON.parse(content)
      if (!Array.isArray(items)) return null
      return items.map((record, index) => ({ row: index + 1, record: record as Row['record'] }))
    } catch {
      return null
    }
  }
  const [header = '', ...lines] = content.split(/\r?\n/)
  const names = header.split(',').map((name) => name.trim())
  if (COLUMNS.some((name) => !names.includes(name))) return null
  return lines
    .map((line, index) => ({ row: index + 2, line }))
    .filter(({ line }) => line.trim() !== '')
    .map(({ row, line }) => {
      const cells = line.split(',').map((cell) => cell.trim())
      const record: Row['record'] = Object.fromEntries(names.map((name, i) => [name, cells[i]]))
      if (/^\d+$/.test(String(record.seat_number))) record.seat_number = Number(record.seat_number)
      return { row, record }
    })
}

function checkRow(
  record: Row['record'],
  zones: Set<string>,
): Seat | Omit<ImportRowError, 'row'> {
  const missing = COLUMNS.filter((name) => record[name] === undefined || record[name] === '')
  if (missing.length > 0) return { reason: 'missing_field', message: `缺少 ${missing.join('、')}` }
  const { zone_code, row_label, seat_number } = record as unknown as Seat
  if (!Number.isInteger(seat_number) || seat_number < 1 || seat_number > 2_147_483_647) {
    return { reason: 'invalid_value', message: 'seat_number 必須是 1 到 2147483647 的整數' }
  }
  if (!zones.has(zone_code)) {
    return { reason: 'unknown_zone', message: `區域 ${zone_code} 不屬於此活動` }
  }
  return { zone_code, row_label, seat_number }
}
