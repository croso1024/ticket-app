import { request } from './client'
import type { Alert, MetricList } from './types'

interface AlertPage {
  items: Alert[]
  next_cursor: string | null
}

export const listMetrics = (windowSeconds: number, signal?: AbortSignal) =>
  request<MetricList>('GET', '/admin/metrics', { query: { window_seconds: windowSeconds }, signal })

export const listAlerts = (status: 'active' | 'resolved', limit: number, signal?: AbortSignal) =>
  request<AlertPage>('GET', '/admin/alerts', { query: { status, limit }, signal })
