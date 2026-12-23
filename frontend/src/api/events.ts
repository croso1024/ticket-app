import { request } from './client'
import type { Event, EventContent, Page, Zone } from './types'

export const EVENT_SORTS = ['-created_at', 'sale_starts_at', '-sale_starts_at'] as const
export type EventSort = (typeof EVENT_SORTS)[number]

export interface EventFilter {
  q?: string
  category?: string
  status?: EventContent['status']
  /** 只列出自己建立的活動。 */
  mine?: true
  sort: EventSort
}

export const listEvents = (filter: EventFilter, cursor?: string, signal?: AbortSignal) =>
  request<Page<EventContent>>('GET', '/events', { query: { ...filter, cursor }, signal })

export const getEvent = (id: number, signal?: AbortSignal) =>
  request<Event>('GET', `/events/${id}`, { signal })

export interface EventBody {
  title: string
  description: string
  category: string
  venue: string
  sale_starts_at: string
  sale_ends_at: string
  zones: Zone[]
}

/** 沒有冪等機制，重送會多建立一筆。 */
export const createEvent = (body: EventBody) => request<Event>('POST', '/events', { body })

/** 只包含要修改的欄位。`version` 為取得活動時的值，已被其他人修改時會被拒絕。 */
export type EventChanges = Partial<EventBody> & { version: number }

export const updateEvent = (id: number, body: EventChanges) =>
  request<Event>('PATCH', `/events/${id}`, { body })

/** 已發布時回覆成功，因此可安全地重送。 */
export const publishEvent = (id: number, version: number) =>
  request<Event>('POST', `/events/${id}/publish`, { body: { version } })

export const deleteEvent = (id: number) => request<undefined>('DELETE', `/events/${id}`)

/** 只限 Admin，不可復原。已結束時回覆成功，因此可安全地重送。 */
export const endSale = (id: number) => request<Event>('POST', `/admin/events/${id}/end-sale`)
