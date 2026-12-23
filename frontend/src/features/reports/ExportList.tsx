import type { UseInfiniteQueryResult } from '@tanstack/react-query'
import { Button, Progress, Spin, Table, type TableColumnsType } from 'antd'

import { hasCode } from '@/api/errors'
import type { ExportJob } from '@/api/types'
import { isAdmin, useUser } from '@/features/auth/session'
import { ErrorNotice, NoticeBox } from '@/shared/errors/NoticeBox'
import { formatDateTime, formatNumber } from '@/shared/format'
import { StatusTag, type TagColor } from '@/shared/StatusTag'
import ui from '@/shared/ui.module.css'

import { exportPercent, STATE_NAMES, useExportState, type ExportState } from './exportState'
import type { useDownloadReport } from './queries'
import styles from './ReportsPage.module.css'

interface ExportListProps {
  list: UseInfiniteQueryResult
  jobs: ExportJob[] | undefined
  offset: number
  highlightedId: number | undefined
  download: ReturnType<typeof useDownloadReport>
  onDelete: (job: ExportJob) => void
}

export function ExportList({ list, jobs, offset, highlightedId, download, onDelete }: ExportListProps) {
  const user = useUser()
  const columns: TableColumnsType<ExportJob> = [
    {
      title: '建立時間',
      dataIndex: 'created_at',
      width: '13%',
      render: (_, job) => formatDateTime(job.created_at),
    },
    { title: '時區', dataIndex: 'timezone', width: '15%', className: styles.breakable },
    {
      title: '狀態',
      key: 'state',
      width: '27%',
      render: (_, job) => <JobState job={job} offset={offset} />,
    },
    {
      title: '訂單筆數',
      key: 'rows',
      width: '18%',
      align: 'right',
      render: (_, job) => rowCount(job),
    },
    {
      title: '檔案保留到',
      dataIndex: 'expires_at',
      width: '13%',
      render: (_, job) => (job.expires_at ? formatDateTime(job.expires_at) : '—'),
    },
    {
      title: '操作',
      key: 'action',
      width: '14%',
      render: (_, job) => (
        <JobActions job={job} offset={offset} download={download} onDelete={() => onDelete(job)} />
      ),
    },
  ]

  return (
    <section className={styles.records}>
      <div className={styles.heading}>
        <h2>匯出紀錄</h2>
        <span className={ui.secondary}>
          {isAdmin(user) ? '列出所有人建立的匯出，無法分辨是由誰建立。' : '只列出你建立的匯出。'}
          檔案完成後保留 24 小時。
        </span>
      </div>
      {download.error && <DownloadError error={download.error} />}
      {/* 更新失敗時保留已顯示的內容 */}
      {list.error && <ErrorNotice error={list.error} />}
      {jobs ? (
        <>
          <Table
            rowKey="id"
            className={ui.number}
            columns={columns}
            dataSource={jobs}
            pagination={false}
            scroll={{ x: 860 }}
            onRow={(job) => ({ 'aria-current': job.id === highlightedId || undefined })}
            locale={{ emptyText: '還沒有匯出紀錄' }}
          />
          {list.hasNextPage && (
            <Button
              className={styles.centered}
              loading={list.isFetchingNextPage}
              onClick={() => void list.fetchNextPage()}
            >
              載入更多
            </Button>
          )}
        </>
      ) : list.error ? (
        <Button className={styles.centered} loading={list.isFetching} onClick={() => void list.refetch()}>
          再試一次
        </Button>
      ) : (
        <Spin aria-label="載入中" />
      )}
    </section>
  )
}

/** 找不到 job 代表已被刪除。活動也不存在時，列表會改為整頁的說明。 */
function DownloadError({ error }: { error: Error }) {
  if (!hasCode(error, 'not_found')) return <ErrorNotice error={error} />
  return (
    <NoticeBox
      notice={{ tone: 'warning', title: '這份報表已被刪除', body: '無法再下載，需要時請重新匯出。' }}
    />
  )
}

function rowCount({ status, processed_rows, total_rows }: ExportJob): string {
  if (total_rows === null || status === 'pending' || status === 'failed') return '—'
  return processed_rows < total_rows
    ? `${formatNumber(processed_rows)}／${formatNumber(total_rows)}`
    : formatNumber(total_rows)
}

const COLORS: Record<ExportState, TagColor> = {
  pending: 'grey',
  running: 'blue',
  saving: 'blue',
  ready: 'green',
  failed: 'red',
  expired: 'grey',
}

function JobState({ job, offset }: { job: ExportJob; offset: number }) {
  const state = useExportState(job, offset)
  const percent = state === 'running' ? exportPercent(job) : null
  return (
    <div className={styles.state}>
      <div className={ui.between}>
        <StatusTag color={COLORS[state]}>{STATE_NAMES[state]}</StatusTag>
        {percent !== null && <span className={ui.small}>{percent}%</span>}
      </div>
      {percent === null ? (
        <span className={`${ui.secondary} ${ui.small}`}>{hintOf(state, job)}</span>
      ) : (
        <Progress
          percent={percent}
          showInfo={false}
          size="small"
          strokeColor="#1D5FD1"
          aria-label="產生進度"
        />
      )}
    </div>
  )
}

function hintOf(state: ExportState, job: ExportJob): string {
  switch (state) {
    case 'pending':
      return '依建立順序產生'
    case 'running':
      return '正在計算訂單筆數'
    case 'saving':
      return '再等幾秒即可下載'
    case 'ready':
      return `完成於 ${formatDateTime(job.finished_at ?? job.created_at)}`
    case 'failed':
      return '系統發生錯誤，請重新匯出'
    case 'expired':
      return '檔案已移除，請重新匯出'
  }
}

interface JobActionsProps {
  job: ExportJob
  offset: number
  download: ReturnType<typeof useDownloadReport>
  onDelete: () => void
}

function JobActions({ job, offset, download, onDelete }: JobActionsProps) {
  const state = useExportState(job, offset)
  const name = `${formatDateTime(job.created_at)}，${job.timezone}`
  return (
    <div className={styles.actions}>
      {state === 'ready' && (
        <Button
          type="link"
          aria-label={`下載 ${name}`}
          // 一次只檢查一個，結果才不會互相覆蓋
          disabled={download.isPending}
          onClick={() => download.mutate(job.id)}
        >
          下載
        </Button>
      )}
      <Button type="link" danger aria-label={`刪除 ${name}`} onClick={onDelete}>
        刪除
      </Button>
    </div>
  )
}
