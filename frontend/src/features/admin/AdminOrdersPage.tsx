import { useInfiniteQuery } from '@tanstack/react-query'
import { Button, Empty, Select, Table, type TableColumnsType } from 'antd'
import { useLayoutEffect, useRef, type ReactNode } from 'react'
import { Link, useLocation, useSearchParams } from 'react-router'

import type { AllOrdersFilter } from '@/api/orders'
import type { OrderContent, OrderStatus } from '@/api/types'
import { openedFromAdminOrders } from '@/features/orders/OrderPage'
import { allOrdersQuery } from '@/features/orders/queries'
import { ErrorNotice } from '@/shared/errors/NoticeBox'
import { formatDateTime, formatMoney, formatSeatRows } from '@/shared/format'
import { PageError, PageLoading } from '@/shared/PageState'
import { SearchInput } from '@/shared/SearchInput'
import { StatusTag } from '@/shared/StatusTag'
import ui from '@/shared/ui.module.css'
import { parseId } from '@/shared/useIdParam'

import styles from './AdminOrdersPage.module.css'
import { ORDER_STATUSES, ORDER_STATUS_TAGS, paymentNote } from './orderStatus'

/** 篩選條件存放在網址，重新整理或返回時保留。 */
function readFilter(params: URLSearchParams) {
  const read = (name: string) => {
    const text = params.get(name)?.trim() ?? ''
    // `null` 代表不合法
    return { text, id: text ? parseId(text) : undefined }
  }
  const selected = params.getAll('status')
  return {
    event: read('event_id'),
    user: read('user_id'),
    statuses: ORDER_STATUSES.filter((status) => selected.includes(status)),
  }
}

export function AdminOrdersPage() {
  const [params, setParams] = useSearchParams()
  const { event, user, statuses } = readFilter(params)

  // 清除一個條件時，另一個輸入框會在同一個事件內失去 focus 並套用。setParams 不會累加先前的修改，
  // 後者會蓋掉前者，因此自行保留最新的內容
  const latest = useRef(params)
  useLayoutEffect(() => {
    latest.current = params
  }, [params])
  const change = (name: string, values: string[]) => {
    const next = new URLSearchParams(latest.current)
    next.delete(name)
    values.forEach((value) => next.append(name, value))
    latest.current = next
    setParams(next)
  }
  const changeId = (name: string, value: string) => {
    const text = value.trim()
    if (text !== (latest.current.get(name)?.trim() ?? '')) change(name, text ? [text] : [])
  }

  return (
    <main className={`${ui.page} ${ui.narrow}`}>
      <div>
        <h1>訂單管理</h1>
        <span className={ui.secondary}>
          所有使用者的訂單，由新到舊。點選訂單編號可以查看內容或代為取消。
        </span>
      </div>
      <div className={styles.filters}>
        <IdFilter
          label="活動編號"
          value={event.text}
          isInvalid={event.id === null}
          onChange={(value) => changeId('event_id', value)}
        />
        <IdFilter
          label="使用者編號"
          value={user.text}
          isInvalid={user.id === null}
          onChange={(value) => changeId('user_id', value)}
        />
        <Select<OrderStatus[]>
          mode="multiple"
          value={statuses}
          placeholder="所有狀態（可複選）"
          aria-label="訂單狀態"
          allowClear
          showSearch={false}
          options={ORDER_STATUSES.map((value) => ({ value, label: ORDER_STATUS_TAGS[value][1] }))}
          onChange={(values) => change('status', values)}
        />
      </div>
      {event.id === null || user.id === null ? (
        // 不可略過不合法的條件，否則會誤以為顯示的是篩選後的結果
        <Empty description="請先修正編號，再查詢訂單" />
      ) : (
        <OrderResults filter={{ eventId: event.id, userId: user.id, statuses }} />
      )}
    </main>
  )
}

interface IdFilterProps {
  label: string
  value: string
  isInvalid: boolean
  onChange: (value: string) => void
}

function IdFilter({ label, value, isInvalid, onChange }: IdFilterProps) {
  return (
    <div>
      <SearchInput
        value={value}
        placeholder={label}
        aria-label={label}
        allowClear
        inputMode="numeric"
        maxLength={20}
        status={isInvalid ? 'error' : undefined}
        onSearch={onChange}
        // 沒有按下 Enter 就操作其他條件時，也必須套用，否則畫面上的編號與結果不符
        onBlur={({ target }) => onChange(target.value)}
      />
      {isInvalid && (
        <span role="alert" className={styles.error}>
          {label}必須是正整數
        </span>
      )}
    </div>
  )
}

function OrderResults({ filter }: { filter: AllOrdersFilter }) {
  const { search } = useLocation()
  const query = useInfiniteQuery(allOrdersQuery(filter))
  if (query.data === undefined) {
    return query.error ? (
      <PageError error={query.error} onRetry={() => void query.refetch()} />
    ) : (
      <PageLoading />
    )
  }

  const columns: TableColumnsType<OrderContent> = [
    {
      title: '訂單',
      dataIndex: 'id',
      width: '13%',
      rowScope: 'row',
      render: (_, order) => (
        <TwoLines note={formatDateTime(order.created_at)}>
          <Link to={`/orders/${order.id}`} state={openedFromAdminOrders(search)}>
            {order.id}
          </Link>
        </TwoLines>
      ),
    },
    {
      title: '活動',
      dataIndex: 'event',
      width: '21%',
      render: (_, { event }) => <TwoLines note={`編號 ${event.id}`}>{event.title}</TwoLines>,
    },
    {
      title: '購買人',
      dataIndex: 'user',
      width: '22%',
      render: (_, { user }) => <TwoLines note={`編號 ${user.id}`}>{user.email}</TwoLines>,
    },
    {
      title: '座位',
      dataIndex: 'items',
      width: '18%',
      render: (_, { items }) => formatSeatRows(items).map((row) => <div key={row}>{row}</div>),
    },
    {
      title: '總計',
      dataIndex: 'total',
      width: '12%',
      align: 'right',
      render: (_, { total }) => formatMoney(total),
    },
    {
      title: '狀態',
      dataIndex: 'status',
      width: '14%',
      render: (_, order) => <OrderStatusCell order={order} />,
    },
  ]

  return (
    <>
      {query.isError && <ErrorNotice error={query.error} />}
      <Table
        rowKey="id"
        className={`${styles.table} ${ui.number}`}
        columns={columns}
        dataSource={query.data.pages.flatMap((page) => page.items)}
        pagination={false}
        size="middle"
        // 改變篩選後，取得結果之前仍是先前的內容
        loading={query.isPlaceholderData}
        locale={{ emptyText: <Empty description="沒有符合條件的訂單" /> }}
      />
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

function TwoLines({ note, children }: { note: string; children: ReactNode }) {
  return (
    <div className={styles.lines}>
      <span>{children}</span>
      <span className={`${ui.secondary} ${ui.small}`}>{note}</span>
    </div>
  )
}

function OrderStatusCell({ order }: { order: OrderContent }) {
  const [color, text] = ORDER_STATUS_TAGS[order.status]
  const note = paymentNote(order)
  return (
    <div className={`${styles.lines} ${styles.status}`}>
      <StatusTag color={color}>{text}</StatusTag>
      {note && <span className={`${ui.secondary} ${ui.small}`}>{note}</span>}
    </div>
  )
}
