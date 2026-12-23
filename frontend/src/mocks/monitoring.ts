import { http, HttpResponse, type JsonBodyType, type RequestHandler } from 'msw'

import type { Alert, MetricList, MetricPoint, User } from '@/api/types'

import { api, errorResponse } from './http'

type Scene = 'normal' | 'alert' | 'stale' | 'empty'

const iso = (ms: number) => new Date(ms).toISOString()
/** 同一秒每次都得到相同的亂數，否則已經顯示的折線會一直改變。 */
const noise = (second: number, seed: number) => {
  const value = Math.sin(second * 12.9898 + seed * 78.233) * 43758.5453
  return value - Math.floor(value) - 0.5
}

/** 模擬監控的端點。數值沒有意義，只用於呈現畫面的各種狀態。 */
export class MonitoringMock {
  scene: Scene = 'normal'
  thresholds: MetricList['thresholds'] = {
    error_rate: 0.01,
    p95_ms: 2000,
    purchase_failure_rate: 0.7,
  }
  /** 測試以此指定告警與每秒的數值。`age` 為距離最新一秒的秒數。 */
  alerts: Alert[] | null = null
  read: ((age: number, at: string) => MetricPoint) | null = null

  readonly handlers: RequestHandler[]
  private readonly startedAt = Date.now()

  constructor(currentUser: () => User | null | Promise<User | null>) {
    const respond = async (read: () => object) => {
      const user = await currentUser()
      if (user === null) return errorResponse(401, 'unauthenticated')
      if (user.role !== 'admin') return errorResponse(403, 'forbidden')
      return HttpResponse.json(read() as JsonBodyType)
    }
    this.handlers = [
      http.get(api('/admin/metrics'), ({ request }) => {
        const seconds = Number(new URL(request.url).searchParams.get('window_seconds') ?? 300)
        return respond(() => this.listMetrics(seconds))
      }),
      http.get(api('/admin/alerts'), ({ request }) => {
        const query = new URL(request.url).searchParams
        const status = query.get('status')
        const limit = Number(query.get('limit') ?? 20)
        return respond(() => {
          const alerts = (this.alerts ?? this.sceneAlerts()).filter(
            ({ resolved_at }) => status === null || (resolved_at === null) === (status === 'active'),
          )
          return {
            items: alerts.slice(0, limit),
            next_cursor: alerts.length > limit ? String(limit) : null,
          }
        })
      }),
    ]
  }

  private listMetrics(seconds: number): MetricList {
    const now = Date.now()
    const end = Math.floor(now / 1000) - 2
    const read = this.read ?? ((age: number, at: string) => this.scenePoint(age, at))
    return {
      items: Array.from({ length: seconds }, (_, i) => {
        const age = seconds - 1 - i
        return read(age, iso((end - age) * 1000))
      }),
      server_time: iso(now),
      thresholds: this.thresholds,
    }
  }

  private scenePoint(age: number, at: string): MetricPoint {
    if ((this.scene === 'stale' && age < 38) || (this.scene === 'empty' && age > 28)) {
      return emptyPoint(at)
    }
    const second = Date.parse(at) / 1000
    const heat = this.scene === 'alert' ? Math.max(0, 1 - age / 110) : 0
    const spread = (seed: number) => 1 + 0.25 * noise(second, seed)
    return {
      at,
      rps: Math.round((1840 + 90 * Math.sin(second / 40)) * spread(1)),
      error_rate: 0.0022 * spread(2),
      latency_ms: {
        p50: Math.round(42 * spread(3)),
        p95: Math.round((430 + heat * 300) * spread(4)),
        p99: Math.round((980 + heat * 500) * spread(5)),
      },
      connections: Math.round(1890 + 40 * Math.sin(second / 90)),
      purchase_failure_rate: Math.min(1, (0.18 + heat * 0.62) * spread(6)),
    }
  }

  private sceneAlerts(): Alert[] {
    const event = { id: 1, title: '冬日星光演唱會' }
    const past = { value: 0, threshold: 0 }
    const at = (seconds: number) => iso(this.startedAt - seconds * 1000)
    const period = (started: number, resolved: number) => ({
      started_at: at(started),
      last_triggered_at: at(resolved + 10),
      resolved_at: at(resolved),
    })
    const active = { last_triggered_at: iso(Date.now()), resolved_at: null }
    return [
      ...(this.scene === 'alert'
        ? [
            {
              id: 5,
              rule: 'background_stalled' as const,
              target: 'release_expired_orders',
              event: null,
              value: (Date.now() - this.startedAt) / 1000 + 69,
              threshold: 10,
              started_at: at(59),
              ...active,
            },
            {
              id: 4,
              rule: 'purchase_failure_rate' as const,
              target: 'event:1',
              event,
              value: 0.78,
              threshold: 0.7,
              started_at: at(78),
              ...active,
            },
          ]
        : []),
      ...(this.scene === 'empty'
        ? []
        : [
            { id: 3, rule: 'latency_p95' as const, target: 'system', event: null, ...past, ...period(7600, 7528) },
            { id: 2, rule: 'purchase_failure_rate' as const, target: 'event:1', event, ...past, ...period(7610, 7574) },
            { id: 1, rule: 'error_rate' as const, target: 'system', event: null, ...past, ...period(66_000, 65_968) },
          ]),
    ]
  }
}

/** 沒有任何副本的資料。 */
export const emptyPoint = (at: string): MetricPoint => ({
  at,
  rps: null,
  error_rate: null,
  latency_ms: null,
  connections: null,
  purchase_failure_rate: null,
})
