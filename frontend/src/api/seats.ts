import { request } from './client'
import type { SeatLayout, SeatSnapshot } from './types'

export const getSeatLayout = (eventId: number, signal?: AbortSignal) =>
  request<SeatLayout>('GET', `/events/${eventId}/seats/layout`, { signal })

export const getSeatSnapshot = (eventId: number, signal?: AbortSignal) =>
  request<SeatSnapshot>('GET', `/events/${eventId}/seats/status`, { signal })

export function seatStreamUrl(eventId: number): string {
  const url = new URL(`/api/v1/events/${eventId}/seats/stream`, window.location.origin)
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
  return url.href
}
