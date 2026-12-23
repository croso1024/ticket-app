import { request } from './client'
import type { Order, OrderContent, OrderStatus, Page } from './types'

export type SeatSelection = { seat_ids: number[] } | { zone_code: string; quantity: number }
export type OrderRequest = { event_id: number } & SeatSelection

export const createOrder = (body: OrderRequest, idempotencyKey: string) =>
  request<Order>('POST', '/orders', { body, headers: { 'Idempotency-Key': idempotencyKey } })

export interface OrderFilter {
  eventId?: number
  statuses?: readonly OrderStatus[]
  cursor?: string
}

export const listOrders = ({ eventId, statuses, cursor }: OrderFilter, signal?: AbortSignal) =>
  request<Page<OrderContent>>('GET', '/orders', {
    query: { event_id: eventId, status: statuses, cursor },
    signal,
  })

export interface AllOrdersFilter {
  eventId?: number
  userId?: number
  statuses?: readonly OrderStatus[]
}

/** 所有人的訂單，只開放 Admin。 */
export const listAllOrders = (
  { eventId, userId, statuses }: AllOrdersFilter,
  cursor?: string,
  signal?: AbortSignal,
) =>
  request<Page<OrderContent>>('GET', '/admin/orders', {
    query: { event_id: eventId, user_id: userId, status: statuses, cursor },
    signal,
  })

export const getOrder = (id: number, signal?: AbortSignal) =>
  request<Order>('GET', `/orders/${id}`, { signal })

export const startPayment = (id: number) => request<Order>('POST', `/orders/${id}/payments`)
export const cancelOrder = (id: number) => request<Order>('POST', `/orders/${id}/cancel`)
