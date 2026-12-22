import { request } from './client'
import type { Event } from './types'

export const getEvent = (id: number, signal?: AbortSignal) =>
  request<Event>('GET', `/events/${id}`, { signal })
