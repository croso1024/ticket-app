import { queryOptions, type Query } from '@tanstack/react-query'

import { hasCode } from '@/api/errors'
import { listAlerts, listMetrics } from '@/api/monitoring'

export const WINDOW_SECONDS = 300
const POLL_MS = 1000
const MAX_ACTIVE = 100
const MAX_RESOLVED = 10

/** 每秒都會重新取得，因此不重試。失敗時保留上一次的資料，由畫面標示已中斷。 */
const polling = {
  retry: false,
  // 每次都是全新的內容，不需逐一比對
  structuralSharing: false,
  // 已不是 Admin 時停止
  refetchInterval: ({ state }: Pick<Query, 'state'>) =>
    hasCode(state.error, 'forbidden') ? (false as const) : POLL_MS,
}

export const metricsQuery = queryOptions({
  ...polling,
  queryKey: ['monitoring', 'metrics'],
  queryFn: ({ signal }) => listMetrics(WINDOW_SECONDS, signal),
})

/** 進行中與已結束一起取得，兩者才會同時更新。 */
export const alertsQuery = queryOptions({
  ...polling,
  queryKey: ['monitoring', 'alerts'],
  queryFn: async ({ signal }) => {
    const [active, resolved] = await Promise.all([
      listAlerts('active', MAX_ACTIVE, signal),
      listAlerts('resolved', MAX_RESOLVED, signal),
    ])
    return {
      active: active.items,
      hasMoreActive: active.next_cursor !== null,
      resolved: resolved.items,
    }
  },
})
