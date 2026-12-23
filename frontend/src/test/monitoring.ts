import type { Alert, MetricPoint } from '@/api/types'
import { AuthMock, MOCK_USERS } from '@/mocks/auth'
import { MonitoringMock } from '@/mocks/monitoring'

import { server } from './server'

/** 預設以 Admin 登入，每秒的數值相同且沒有告警。 */
export function startMonitoring(role: keyof typeof MOCK_USERS = 'admin') {
  const auth = new AuthMock()
  auth.current = MOCK_USERS[role]
  const mock = new MonitoringMock(() => auth.current)
  mock.alerts = []
  mock.read = (_, at) => metricPoint({ at })
  server.use(...auth.handlers, ...mock.handlers)
  return { auth, mock }
}

export const metricPoint = (fields: Partial<MetricPoint> = {}): MetricPoint => ({
  at: '2026-12-24T04:00:00Z',
  rps: 1840,
  error_rate: 0.0022,
  latency_ms: { p50: 42, p95: 446, p99: 1222 },
  connections: 2000,
  purchase_failure_rate: 0.179,
  ...fields,
})

let nextId = 1

export const alertOf = (fields: Partial<Alert>): Alert => ({
  id: nextId++,
  rule: 'error_rate',
  target: 'system',
  event: null,
  value: 0.05,
  threshold: 0.01,
  started_at: new Date().toISOString(),
  last_triggered_at: new Date().toISOString(),
  resolved_at: null,
  ...fields,
})
