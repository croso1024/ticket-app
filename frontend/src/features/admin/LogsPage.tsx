import { useInfiniteQuery } from '@tanstack/react-query'
import { Button, Empty, Table, type TableColumnsType } from 'antd'
import { Link, useSearchParams } from 'react-router'

import { fieldErrors } from '@/api/errors'
import type { LogEntry } from '@/api/types'
import { ErrorNotice } from '@/shared/errors/NoticeBox'
import { formatLogTime } from '@/shared/format'
import { PageLoading } from '@/shared/PageState'
import { SearchInput } from '@/shared/SearchInput'
import { StatusTag, type TagColor } from '@/shared/StatusTag'
import ui from '@/shared/ui.module.css'

import styles from './AdminPages.module.css'
import { logListQuery } from './queries'

const SERVICES: Record<string, string> = { api: 'API', worker: 'Worker', payment: '金流服務' }
const LEVELS: Record<LogEntry['level'], TagColor> = {
  debug: 'grey',
  info: 'grey',
  warning: 'orange',
  error: 'red',
}

type LogRow = LogEntry & { key: number }

/** 以請求編號查詢各服務的日誌（M13）。使用者回報錯誤時，會附上畫面顯示的編號。 */
export function LogsPage() {
  const [params, setParams] = useSearchParams()
  const requestId = params.get('request_id')?.trim() ?? ''
  const query = useInfiniteQuery(logListQuery(requestId))
  const [invalid] = fieldErrors(query.error)

  const search = (value: string) => {
    const next = value.trim()
    // 日誌為批次寫入，相同的編號可能需要再查一次
    if (next === requestId) void (next && query.refetch())
    else setParams(next ? { request_id: next } : {})
  }

  return (
    <main className={ui.page}>
      <h1>日誌查詢</h1>
      <div>
        <SearchInput
          value={requestId}
          placeholder="錯誤訊息或 X-Request-ID 標頭的編號"
          aria-label="請求編號"
          enterButton="查詢"
          status={invalid && 'error'}
          maxLength={64}
          onSearch={search}
        />
        {invalid && (
          <span role="alert" className={styles.error}>
            {invalid.message}
          </span>
        )}
      </div>
      {query.error && !invalid && <ErrorNotice error={query.error} />}
      {query.data && (
        <LogTable rows={query.data.pages.flatMap((page) => page.items)} requestId={requestId} />
      )}
      {query.isLoading && <PageLoading />}
      {query.hasNextPage && (
        <div>
          <Button loading={query.isFetchingNextPage} onClick={() => void query.fetchNextPage()}>
            載入更多
          </Button>
        </div>
      )}
    </main>
  )
}

function LogTable({ rows, requestId }: { rows: LogEntry[]; requestId: string }) {
  const columns: TableColumnsType<LogRow> = [
    {
      title: '時間',
      dataIndex: 'logged_at',
      className: `${ui.number} ${styles.time}`,
      render: (_, entry) => formatLogTime(entry.logged_at),
    },
    {
      title: '服務',
      dataIndex: 'service',
      render: (_, entry) => (
        <span title={entry.instance_id}>{SERVICES[entry.service] ?? entry.service}</span>
      ),
    },
    {
      title: '等級',
      dataIndex: 'level',
      render: (_, entry) => <StatusTag color={LEVELS[entry.level]}>{entry.level}</StatusTag>,
    },
    { title: '事件', dataIndex: 'event' },
    {
      title: '內容',
      dataIndex: 'payload',
      render: (_, entry) => <Payload payload={entry.payload} />,
    },
    {
      title: '相關的請求',
      key: 'related',
      className: styles.breakable,
      render: (_, entry) => <RelatedRequest entry={entry} requestId={requestId} />,
    },
  ]
  return (
    <Table
      columns={columns}
      // 日誌沒有編號。只會在最後增加，因此可使用順序
      dataSource={rows.map((entry, key) => ({ ...entry, key }))}
      pagination={false}
      size="middle"
      locale={{
        emptyText: (
          <Empty description="查無日誌。剛結束的請求可能稍後才查得到，請過幾秒再查詢一次" />
        ),
      }}
    />
  )
}

/** 例外的 traceback 很長，保留換行並單獨顯示。 */
function Payload({ payload }: { payload: LogEntry['payload'] }) {
  const entries = Object.entries(payload)
  const isMultiline = (value: unknown) => typeof value === 'string' && value.includes('\n')
  const short = Object.fromEntries(entries.filter(([, value]) => !isMultiline(value)))
  return (
    <>
      <pre className={styles.payload}>{JSON.stringify(short)}</pre>
      {entries
        .filter(([, value]) => isMultiline(value))
        .map(([name, value]) => (
          <details key={name}>
            <summary>{name}</summary>
            <pre className={styles.payload}>{String(value)}</pre>
          </details>
        ))}
    </>
  )
}

/** 由此請求引發，或引發此請求的另一個請求。 */
function RelatedRequest({ entry, requestId }: { entry: LogEntry; requestId: string }) {
  const related = [entry.request_id, entry.parent_request_id].find(
    (id) => id !== null && id !== requestId,
  )
  return related ? (
    <Link to={`/admin/logs?${new URLSearchParams({ request_id: related })}`}>{related}</Link>
  ) : null
}
