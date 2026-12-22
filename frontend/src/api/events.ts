import { request } from './client'
import type { Event, EventContent, Page } from './types'

export const EVENT_SORTS = ['-created_at', 'sale_starts_at', '-sale_starts_at'] as const
export type EventSort = (typeof EVENT_SORTS)[number]

export interface EventFilter {
  q?: string
  category?: string
  sort: EventSort
}

export const listEvents = (filter: EventFilter, cursor?: string, signal?: AbortSignal) =>
  request<Page<EventContent>>('GET', '/events', { query: { ...filter, cursor }, signal })

export const getEvent = (id: number, signal?: AbortSignal) =>
  request<Event>('GET', `/events/${id}`, { signal })

/** 只限 Admin，不可復原。已結束時回覆成功，因此可安全地重送。 */
export const endSale = (id: number) => request<Event>('POST', `/admin/events/${id}/end-sale`)
