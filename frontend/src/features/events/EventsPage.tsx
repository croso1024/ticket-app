import {
  useInfiniteQuery,
  type InfiniteData,
  type UseInfiniteQueryResult,
} from '@tanstack/react-query'
import { Button, Empty, Input, Select } from 'antd'
import { Link, useSearchParams } from 'react-router'

import { EVENT_SORTS, type EventFilter, type EventSort } from '@/api/events'
import type { EventContent, Page } from '@/api/types'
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

/** 篩選條件存放在網址，重新整理或返回時保留。 */
function readFilter(params: URLSearchParams): EventFilter {
  const sort = EVENT_SORTS.find((item) => item === params.get('sort')) ?? '-created_at'
  return { q: params.get('q') || undefined, category: params.get('category') || undefined, sort }
}

export function EventsPage() {
  const [params, setParams] = useSearchParams()
  const filter = readFilter(params)
  const query = useInfiniteQuery(eventListQuery(filter))

  const change = (name: keyof EventFilter, value: string) =>
    setParams((current) => {
      const next = new URLSearchParams(current)
      if (value.trim()) next.set(name, value.trim())
      else next.delete(name)
      return next
    })

  return (
    <main className={`${ui.page} ${ui.narrow}`}>
      <h1>活動</h1>
      <div className={styles.filters}>
        <Input.Search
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
  const serverTime = pages.at(-1)?.server_time
  const offset = serverTime ? clockOffset(serverTime, query.dataUpdatedAt) : 0
  return (
    <>
      {events.length === 0 && <Empty description="沒有符合條件的活動" />}
      {events.map((event) => (
        <EventItem key={event.id} event={event} offset={offset} />
      ))}
      {query.isFetchNextPageError && <ErrorNotice error={query.error} />}
      {query.hasNextPage && (
        <Button loading={query.isFetchingNextPage} onClick={() => void query.fetchNextPage()}>
          載入更多
        </Button>
      )}
    </>
  )
}

function EventItem({ event, offset }: { event: EventContent; offset: number }) {
  const phase = useServerClock(offset, (now) => salePhase(event, now))
  const prices = event.zones.map((zone) => zone.price)
  const [low, high] = [Math.min(...prices), Math.max(...prices)]
  return (
    <Link to={`/events/${event.id}`} className={`${ui.card} ${styles.item}`}>
      <div>
        <h2>{event.title}</h2>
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
