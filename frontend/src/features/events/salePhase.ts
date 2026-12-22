import { useQueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'

import type { Event, EventContent, SaleStatus } from '@/api/types'
import { useServerClock } from '@/shared/time/serverClock'

import { eventQuery } from './queries'

/** 以校正後的時間計算售票狀態，判斷順序與後端相同（docs/API.md「活動」）。 */
export function salePhase(
  event: Pick<EventContent, 'status' | 'sale_starts_at' | 'sale_ends_at'>,
  serverNow: number,
): SaleStatus {
  if (event.status !== 'published') return 'not_published'
  if (serverNow >= Date.parse(event.sale_ends_at)) return 'ended'
  return serverNow < Date.parse(event.sale_starts_at) ? 'not_started' : 'on_sale'
}

const MAX_REFRESH_DELAY_MS = 2000

/**
 * 目前的售票狀態。時間到達時立即改變，不等待後端，結果仍以後端為準（U1）。
 *
 * 隨後在 0～2 秒內隨機重新取得活動，避免開賣瞬間所有人同時送出請求。
 */
export function useSalePhase(event: Event, offset: number): SaleStatus {
  const queryClient = useQueryClient()
  const phase = useServerClock(offset, (now) => salePhase(event, now))
  const isOutdated = phase !== event.sale_status

  useEffect(() => {
    if (!isOutdated) return
    const timer = setTimeout(
      () => void queryClient.invalidateQueries({ queryKey: eventQuery(event.id).queryKey }),
      Math.random() * MAX_REFRESH_DELAY_MS,
    )
    return () => clearTimeout(timer)
  }, [queryClient, event.id, isOutdated])

  return phase
}
