import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { Button } from 'antd'
import { useState } from 'react'
import { Link, useNavigate } from 'react-router'

import { ApiError } from '@/api/errors'
import type { Event, ExportJob } from '@/api/types'
import { canExportReports, canManageEvent, useUser } from '@/features/auth/session'
import { eventQuery } from '@/features/events/queries'
import { PageError, PageLoading } from '@/shared/PageState'
import { clockOffset } from '@/shared/time/serverClock'
import ui from '@/shared/ui.module.css'
import { useIdParam } from '@/shared/useIdParam'

import { DeleteExportModal } from './DeleteExportModal'
import { ExportForm } from './ExportForm'
import { ExportList } from './ExportList'
import { isUnfinished } from './exportState'
import {
  exportListQuery,
  isReportsUnavailable,
  useCreateExport,
  useDownloadReport,
} from './queries'
import styles from './ReportsPage.module.css'

export function ReportsPage() {
  const id = useIdParam('eventId')
  if (id === null) return <PageError error={new ApiError('not_found')} />
  return <ReportsLoader key={id} id={id} />
}

function ReportsLoader({ id }: { id: number }) {
  const user = useUser()
  const { data: event, dataUpdatedAt, error, refetch } = useQuery(eventQuery(id))
  if (event === undefined) {
    return error ? <PageError error={error} onRetry={() => void refetch()} /> : <PageLoading />
  }
  // 不送出一定會被拒絕的請求
  if (!canExportReports(user, event)) return <PageError error={new ApiError('forbidden')} />
  return <Reports event={event} offset={clockOffset(event.server_time, dataUpdatedAt)} />
}

/** 匯出的回應沒有 `server_time`，因此以活動的回應校正時間。 */
function Reports({ event, offset }: { event: Event; offset: number }) {
  const user = useUser()
  const navigate = useNavigate()
  const list = useInfiniteQuery(exportListQuery(event.id))
  const create = useCreateExport(event.id)
  const download = useDownloadReport(event.id, offset)
  const [deleting, setDeleting] = useState<ExportJob | null>(null)
  const [isAsking, setIsAsking] = useState(false)
  const jobs = list.data?.pages.flatMap((page) => page.items)

  // 確認期間不可清除，否則之後不會顯示無法下載的原因
  const clearDownloadError = () => {
    if (!download.isPending) download.reset()
  }

  if (isReportsUnavailable(list.error)) return <PageError error={list.error} />
  return (
    <main className={`${ui.page} ${ui.narrow}`}>
      <div className={styles.head}>
        <div>
          <Link to={`/events/${event.id}`} className={styles.back}>
            返回活動頁
          </Link>
          <h1>報表</h1>
          <span className={ui.secondary}>
            {event.title}，活動編號 {event.id}
          </span>
        </div>
        {canManageEvent(user, event) && (
          <Button onClick={() => void navigate(`/events/${event.id}/manage`)}>管理活動</Button>
        )}
      </div>
      <ExportForm
        create={create}
        unfinished={jobs?.filter(isUnfinished).length ?? 0}
        onStart={clearDownloadError}
      />
      <ExportList
        list={list}
        jobs={jobs}
        offset={offset}
        highlightedId={create.data?.job.id}
        download={download}
        onDelete={(job) => {
          clearDownloadError()
          setDeleting(job)
          setIsAsking(true)
        }}
      />
      {deleting && (
        <DeleteExportModal
          key={deleting.id}
          // 關閉後仍保留元件，focus 才會回到原本的按鈕
          open={isAsking}
          // 視窗開啟期間可能完成，因此以列表中最新的內容顯示
          job={jobs?.find(({ id }) => id === deleting.id) ?? deleting}
          offset={offset}
          onClose={() => setIsAsking(false)}
        />
      )}
    </main>
  )
}
