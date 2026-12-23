import { Button, Table, type TableColumnsType } from 'antd'

import { hasCode } from '@/api/errors'
import type { ImportJobSummary } from '@/api/types'
import { ErrorNotice, NoticeBox } from '@/shared/errors/NoticeBox'
import { formatDateTime, formatNumber } from '@/shared/format'
import { StatusTag } from '@/shared/StatusTag'
import ui from '@/shared/ui.module.css'

import styles from './ImportSection.module.css'
import { hasCheckedRows, isImportUnavailable, isUnfinished, MODE_NAMES, tagOf } from './importState'
import type { useImports } from './queries'

interface ImportHistoryProps extends ReturnType<typeof useImports> {
  shownIds: number[]
  onView: (job: ImportJobSummary) => void
}

export function ImportHistory({ list, jobs, shownIds, onView }: ImportHistoryProps) {
  const columns: TableColumnsType<ImportJobSummary> = [
    {
      title: '檔案',
      dataIndex: 'file_name',
      width: '22%',
      render: (_, { file_name }) => (
        <bdi className={styles.name} title={file_name}>
          {file_name}
        </bdi>
      ),
    },
    { title: '模式', dataIndex: 'mode', width: '18%', render: (_, { mode }) => MODE_NAMES[mode] },
    {
      title: '狀態',
      key: 'state',
      width: '16%',
      render: (_, job) => {
        const { color, name } = tagOf(job)
        return <StatusTag color={color}>{name}</StatusTag>
      },
    },
    {
      title: '寫入座位',
      key: 'imported',
      width: '12%',
      align: 'right',
      render: (_, job) => (isUnfinished(job) ? '—' : formatNumber(job.imported_count)),
    },
    {
      title: '錯誤列',
      key: 'errors',
      width: '10%',
      align: 'right',
      render: (_, job) => (hasCheckedRows(job) ? formatNumber(job.error_count) : '—'),
    },
    {
      title: '上傳時間',
      dataIndex: 'created_at',
      width: '14%',
      render: (_, job) => formatDateTime(job.created_at),
    },
    {
      title: '操作',
      key: 'action',
      width: '8%',
      render: (_, job) => (
        <Button
          type="link"
          className={styles.view}
          aria-label={`查看 ${job.file_name}，${formatDateTime(job.created_at)}`}
          onClick={() => onView(job)}
        >
          查看
        </Button>
      ),
    },
  ]
  return (
    <div className={styles.block}>
      <h3>匯入紀錄</h3>
      <ListError list={list} hasJobs={jobs !== undefined} />
      {jobs && (
        <Table
          rowKey="id"
          className={ui.number}
          columns={columns}
          dataSource={jobs}
          pagination={false}
          scroll={{ x: 820 }}
          onRow={({ id }) => ({ 'aria-current': shownIds.includes(id) || undefined })}
          locale={{ emptyText: '還沒有匯入紀錄' }}
        />
      )}
      {list.hasNextPage && (
        <Button
          className={styles.centered}
          loading={list.isFetchingNextPage}
          onClick={() => void list.fetchNextPage()}
        >
          載入更多
        </Button>
      )}
    </div>
  )
}

/** 更新失敗時保留已顯示的內容，並自動再試。 */
function ListError({ list, hasJobs }: { list: ImportHistoryProps['list']; hasJobs: boolean }) {
  const { error } = list
  if (hasCode(error, 'not_found')) {
    return (
      <NoticeBox
        notice={{
          tone: 'error',
          title: '找不到這場活動',
          body: '活動可能已被刪除，因此無法匯入座位。',
        }}
      />
    )
  }
  if (isImportUnavailable(error) || (error && hasJobs)) return <ErrorNotice error={error} />
  if (hasJobs) return null
  // 還沒有內容時，每次重試都會先清除 error，不可依此顯示，否則會不斷閃爍
  return (
    <NoticeBox
      notice={{ tone: 'error', title: '無法取得匯入紀錄', body: '系統會自動再試，你也可以立即重試。' }}
    >
      <button type="button" disabled={list.isFetching} onClick={() => void list.refetch()}>
        {list.isFetching ? '載入中…' : '再試一次'}
      </button>
    </NoticeBox>
  )
}
