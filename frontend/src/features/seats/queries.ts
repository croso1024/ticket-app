import { queryOptions } from '@tanstack/react-query'

import { getSeatLayout } from '@/api/seats'
import type { EventContent } from '@/api/types'

/** 同一個活動所有的座位配置。匯入成功後必須使其失效，否則已開啟的畫面不會更新。 */
export const layoutKey = (eventId: number) => ['seats', 'layout', eventId] as const

/**
 * 發布後座位不再改變；草稿仍可能匯入新座位。
 * 活動可能由其他人發布，因此以狀態區分，避免已發布的活動一直使用草稿時的內容。
 */
export const layoutQuery = (event: Pick<EventContent, 'id' | 'status'>) =>
  queryOptions({
    queryKey: [...layoutKey(event.id), event.status],
    queryFn: ({ signal }) => getSeatLayout(event.id, signal),
    staleTime: event.status === 'published' ? Infinity : 0,
  })
