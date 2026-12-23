import {
  useInfiniteQuery,
  type InfiniteData,
  type UseInfiniteQueryResult,
} from '@tanstack/react-query'
import { Button, Empty, Input, Segmented, Select } from 'antd'
import { useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router'

import { EVENT_SORTS, type EventFilter, type EventSort } from '@/api/events'
import type { EventContent, Page } from '@/api/types'
import { canCreateEvent, canManageEvent, useUser } from '@/features/auth/session'
import { ErrorNotice } from '@/shared/errors/NoticeBox'
import { PageError, PageLoading } from '@/shared/PageState'
import { formatDateTime, formatMoney } from '@/shared/format'
import { clockOffset, useServerClock } from '@/shared/time/serverClock'
import ui from '@/shared/ui.module.css'

import styles from './EventsPage.module.css'
import { eventListQuery } from './queries'
import { SaleBadge } from './SaleBadge'
import { salePhase } from './salePhase'

const SORT_NAMES: Record<EventSort, string> = {
  '-created_at': '最新建立',
  sale_starts_at: '開賣時間由早到晚',
  '-sale_starts_at': '開賣時間由晚到早',
}

const STATUSES = [
  { value: 'draft', label: '草稿' },
  { value: 'published', label: '已發布' },
] as const

/** 篩選條件存放在網址，重新整理或返回時保留。 */
function readFilter(params: URLSearchParams, canChooseMine: boolean): EventFilter {
  const sort = EVENT_SORTS.find((item) => item === params.get('sort')) ?? '-created_at'
  return {
    q: params.get('q') || undefined,
    category: params.get('category') || undefined,
    status: STATUSES.find(({ value }) => value === params.get('status'))?.value,
    mine: canChooseMine && params.get('mine') === 'true' ? true : undefined,
    sort,
  }
}

export function EventsPage() {
  const user = useUser()
  const navigate = useNavigate()
  const [params, setParams] = useSearchParams()
  const canCreate = canCreateEvent(user)
  const filter = readFilter(params, canCreate)
  const query = useInfiniteQuery(eventListQuery(filter))

  const change = (name: keyof EventFilter, value: string | undefined) =>
    setParams((current) => {
      const next = new URLSearchParams(current)
      if (value?.trim()) next.set(name, value.trim())
      else next.delete(name)
      return next
    })

  return (
    <main className={`${ui.page} ${ui.narrow}`}>
      <div className={styles.top}>
        <h1>活動</h1>
        {canCreate && (
          <Button type="primary" onClick={() => void navigate('/events/new')}>
            建立活動
          </Button>
        )}
      </div>
      <div className={styles.filters}>
        {canCreate && (
          <Segmented
            className={styles.views}
            aria-label="活動範圍"
            value={filter.mine ? 'mine' : 'all'}
            options={[
              { value: 'all', label: '所有活動' },
              { value: 'mine', label: '我的活動' },
            ]}
            onChange={(value) => change('mine', value === 'mine' ? 'true' : undefined)}
          />
        )}
        <Select
          className={styles.status}
          value={filter.status}
          placeholder="所有狀態"
          aria-label="狀態"
          allowClear
          options={[...STATUSES]}
          onChange={(value: string | undefined) => change('status', value)}
        />
        <Input.Search
          className={styles.search}
          key={`q-${filter.q ?? ''}`}
          defaultValue={filter.q}
          placeholder="搜尋活動標題"
          aria-label="搜尋活動標題"
          allowClear
          maxLength={200}
          onSearch={(value) => change('q', value)}
        />
        <Input.Search
          key={`category-${filter.category ?? ''}`}
          defaultValue={filter.category}
          placeholder="分類，例如：演唱會"
          aria-label="分類"
          allowClear
          maxLength={50}
          onSearch={(value) => change('category', value)}
        />
        <Select
          value={filter.sort}
          aria-label="排序"
          options={EVENT_SORTS.map((value) => ({ value, label: SORT_NAMES[value] }))}
          onChange={(value) => change('sort', value)}
        />
      </div>
      {query.data ? (
        <EventList query={query} />
      ) : query.error ? (
        <PageError error={query.error} onRetry={() => void query.refetch()} />
      ) : (
        <PageLoading />
      )}
    </main>
  )
}

type EventListResult = UseInfiniteQueryResult<InfiniteData<Page<EventContent>>>

function EventList({ query }: { query: EventListResult }) {
  const pages = query.data?.pages ?? []
  const events = pages.flatMap((page) => page.items)
  const offset = useListOffset(query)
  return (
    <>
      {events.length === 0 && <Empty description="沒有符合條件的活動" />}
      {events.map((event) => (
        <EventItem key={event.id} event={event} offset={offset} />
      ))}
      {query.isError && <ErrorNotice error={query.error} />}
      {query.hasNextPage && (
        <Button
          className={styles.more}
          loading={query.isFetchingNextPage}
          onClick={() => void query.fetchNextPage()}
        >
          載入更多
        </Button>
      )}
    </>
  )
}

/** 改變篩選期間沿用前一次的列表，但 `dataUpdatedAt` 屬於新的查詢，此時為 0，因此也沿用前一次的時間差。 */
function useListOffset({ data, dataUpdatedAt, isPlaceholderData }: EventListResult): number {
  const [previous, setPrevious] = useState(0)
  const serverTime = data?.pages.at(-1)?.server_time
  const offset = serverTime && !isPlaceholderData ? clockOffset(serverTime, dataUpdatedAt) : previous
  if (offset !== previous) setPrevious(offset)
  return offset
}

function EventItem({ event, offset }: { event: EventContent; offset: number }) {
  const user = useUser()
  const phase = useServerClock(offset, (now) => salePhase(event, now))
  // 草稿還不能購票，因此直接進入管理頁（U18）
  const isManageable = event.status === 'draft' && canManageEvent(user, event)
  const prices = event.zones.map((zone) => zone.price)
  const [low, high] = [Math.min(...prices), Math.max(...prices)]
  return (
    <Link
      to={isManageable ? `/events/${event.id}/manage` : `/events/${event.id}`}
      className={`${ui.card} ${styles.item}`}
    >
      <div>
        <div className={styles.title}>
          <h2>{event.title}</h2>
          {event.created_by === user.id && <span className={styles.own}>我建立的</span>}
        </div>
        <div className={ui.secondary}>
          {event.category}，{event.venue}
        </div>
        <div className={`${ui.secondary} ${ui.small} ${ui.number}`}>
          售票時間 {formatDateTime(event.sale_starts_at)}～{formatDateTime(event.sale_ends_at)}
        </div>
      </div>
      <div className={`${styles.side} ${ui.number}`}>
        <SaleBadge state={phase} />
        <strong>{low === high ? formatMoney(low) : `${formatMoney(low)}～${formatMoney(high)}`}</strong>
      </div>
    </Link>
  )
}
