import { useInfiniteQuery } from '@tanstack/react-query'
import { Button, Select, Table, type TableColumnsType } from 'antd'
import { useState } from 'react'
import { useSearchParams } from 'react-router'

import type { UserFilter } from '@/api/admin'
import type { ManagedUser } from '@/api/types'
import { useUser } from '@/features/auth/session'
import { ErrorNotice } from '@/shared/errors/NoticeBox'
import { formatDateTime } from '@/shared/format'
import { PageError, PageLoading } from '@/shared/PageState'
import { SearchInput } from '@/shared/SearchInput'
import { StatusTag } from '@/shared/StatusTag'
import ui from '@/shared/ui.module.css'

import styles from './AdminPages.module.css'
import { EditUserModal } from './EditUserModal'
import { userListQuery } from './queries'
import { ROLE_NAMES, ROLES } from './roles'

const STATUSES = [
  { value: 'true', label: '啟用中' },
  { value: 'false', label: '已停用' },
]

/** 篩選條件存放在網址，重新整理或返回時保留。 */
function readFilter(params: URLSearchParams): UserFilter {
  const status = STATUSES.find(({ value }) => value === params.get('is_active'))
  return {
    q: params.get('q') || undefined,
    role: ROLES.find((role) => role === params.get('role')),
    is_active: status && status.value === 'true',
  }
}

export function UsersPage() {
  const operator = useUser()
  const [params, setParams] = useSearchParams()
  const [editing, setEditing] = useState<ManagedUser | null>(null)
  const filter = readFilter(params)
  const query = useInfiniteQuery(userListQuery(filter))

  const change = (name: keyof UserFilter, value: string | undefined) =>
    setParams((current) => {
      const next = new URLSearchParams(current)
      if (value?.trim()) next.set(name, value.trim())
      else next.delete(name)
      return next
    })

  const columns: TableColumnsType<ManagedUser> = [
    { title: 'Email', dataIndex: 'email', className: styles.breakable },
    { title: '角色', dataIndex: 'role', render: (_, user) => ROLE_NAMES[user.role] },
    {
      title: '狀態',
      dataIndex: 'is_active',
      render: (_, user) =>
        user.is_active ? (
          <StatusTag color="green">啟用中</StatusTag>
        ) : (
          <StatusTag color="grey">已停用</StatusTag>
        ),
    },
    {
      title: '建立時間',
      dataIndex: 'created_at',
      className: ui.number,
      render: (_, user) => formatDateTime(user.created_at),
    },
    {
      title: '操作',
      key: 'action',
      render: (_, user) =>
        user.id === operator.id ? (
          <span className={ui.secondary}>目前的帳號</span>
        ) : (
          <Button size="small" aria-label={`修改 ${user.email}`} onClick={() => setEditing(user)}>
            修改
          </Button>
        ),
    },
  ]

  return (
    <main className={`${ui.page} ${ui.narrow}`}>
      <h1>使用者</h1>
      <div className={styles.filters}>
        <SearchInput
          value={filter.q ?? ''}
          placeholder="搜尋 email"
          aria-label="搜尋 email"
          allowClear
          maxLength={254}
          onSearch={(value) => change('q', value)}
        />
        <Select
          value={filter.role}
          placeholder="所有角色"
          aria-label="角色"
          allowClear
          options={ROLES.map((value) => ({ value, label: ROLE_NAMES[value] }))}
          onChange={(value: string | undefined) => change('role', value)}
        />
        <Select
          value={filter.is_active === undefined ? undefined : String(filter.is_active)}
          placeholder="所有狀態"
          aria-label="狀態"
          allowClear
          options={STATUSES}
          onChange={(value: string | undefined) => change('is_active', value)}
        />
      </div>
      {query.data ? (
        <>
          {query.isError && <ErrorNotice error={query.error} />}
          <Table
            rowKey="id"
            columns={columns}
            dataSource={query.data.pages.flatMap((page) => page.items)}
            pagination={false}
            locale={{ emptyText: '沒有符合條件的使用者' }}
          />
          {query.hasNextPage && (
            <Button loading={query.isFetchingNextPage} onClick={() => void query.fetchNextPage()}>
              載入更多
            </Button>
          )}
        </>
      ) : query.error ? (
        <PageError error={query.error} onRetry={() => void query.refetch()} />
      ) : (
        <PageLoading />
      )}
      {editing && <EditUserModal key={editing.id} user={editing} onClose={() => setEditing(null)} />}
    </main>
  )
}
