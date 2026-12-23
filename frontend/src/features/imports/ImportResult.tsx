import {
  CheckCircleFilled,
  ClockCircleFilled,
  CloseCircleFilled,
  ExclamationCircleFilled,
} from '@ant-design/icons'
import { useQuery } from '@tanstack/react-query'
import { Button, Progress, Spin, Table, type TableColumnsType } from 'antd'
import type { ReactNode, Ref } from 'react'

import { importErrorsUrl } from '@/api/imports'
import type { ImportJob, ImportJobSummary, ImportMode, ImportRowError } from '@/api/types'
import { ErrorNotice, NoticeBox } from '@/shared/errors/NoticeBox'
import type { Notice } from '@/shared/errors/messages'
import { formatDateTime, formatNumber } from '@/shared/format'
import ui from '@/shared/ui.module.css'

import styles from './ImportSection.module.css'
import {
  describeJob,
  importPercent,
  isUnfinished,
  MODE_NAMES,
  reasonName,
  type JobSummary,
} from './importState'
import { importQuery } from './queries'

const ICONS: Record<JobSummary['tone'], ReactNode> = {
  grey: <ClockCircleFilled />,
  blue: <ClockCircleFilled />,
  green: <CheckCircleFilled />,
  orange: <ExclamationCircleFilled />,
  red: <CloseCircleFilled />,
}

interface ImportResultProps {
  job: ImportJobSummary
  canImport: boolean
  /** 上傳時已有相同檔案的 job，此為這次選擇的模式。 */
  requestedMode?: ImportMode
  ref?: Ref<HTMLElement>
}

/** 一個匯入的進度或結果，以及前 100 筆錯誤。 */
export function ImportResult({ job, canImport, requestedMode, ref }: ImportResultProps) {
  const { tone, title, stats, body } = describeJob(job, canImport, requestedMode !== undefined)
  const percent = importPercent(job)
  const hasErrors = !isUnfinished(job) && job.error_count > 0
  return (
    <>
      <section ref={ref} tabIndex={-1} aria-label={`匯入結果：${job.file_name}`} className={styles.job}>
        {/* 因系統錯誤而失敗時可以重新上傳（I15），不可說明為先前已經匯入 */}
        {requestedMode && job.failure_reason !== 'internal_error' && (
          <NoticeBox notice={describeRepeated(job, requestedMode)} />
        )}
        <div className={styles.head}>
          <span aria-hidden className={`${styles.tone} ${styles[tone]}`}>
            {ICONS[tone]}
          </span>
          <div>
            {/* 只通知狀態的改變，不包含每秒更新的列數 */}
            <div role="status">
              <h3>{title}</h3>
            </div>
            <span className={`${ui.secondary} ${ui.small} ${styles.breakable}`}>
              <bdi>{job.file_name}</bdi>，{MODE_NAMES[job.mode]}
              {job.finished_at && `，${formatDateTime(job.finished_at)}`}
            </span>
          </div>
        </div>
        {percent !== null && (
          <div>
            <div className={`${ui.between} ${ui.number}`}>
              <span>
                {formatNumber(job.processed_rows)}／{formatNumber(job.total_rows ?? 0)} 列
              </span>
              <strong>{percent}%</strong>
            </div>
            <Progress percent={percent} showInfo={false} strokeColor="#1D5FD1" aria-label="寫入進度" />
          </div>
        )}
        {stats.length > 0 && (
          <dl className={`${styles.stats} ${ui.number}`}>
            {stats.map(({ label, value }) => (
              <div key={label}>
                <dt className={`${ui.secondary} ${ui.small}`}>{label}</dt>
                <dd>{formatNumber(value)}</dd>
              </div>
            ))}
          </dl>
        )}
        {body && <p>{body}</p>}
        {hasErrors && (
          <div>
            {/* 由瀏覽器直接存檔（U24）。必須有 download，否則後端回覆錯誤時，整個頁面會變成 JSON */}
            <Button href={importErrorsUrl(job.event_id, job.id).href} download>
              下載完整錯誤報告（CSV）
            </Button>
          </div>
        )}
      </section>
      {hasErrors && <ImportErrors job={job} />}
    </>
  )
}

function describeRepeated(job: ImportJobSummary, requestedMode: ImportMode): Notice {
  const isDifferentMode = job.mode !== requestedMode
  const modes = (when: string) =>
    `${when}使用「${MODE_NAMES[job.mode]}」，與這次選擇的「${MODE_NAMES[requestedMode]}」不同。`
  if (isUnfinished(job)) {
    return {
      tone: 'info',
      title: '這個檔案已經在匯入，沒有重複執行',
      body: `以下是目前的進度。${isDifferentMode ? modes('') : ''}`,
    }
  }
  return {
    tone: 'info',
    title: '這個檔案先前已經匯入，沒有重複執行',
    body: isDifferentMode
      ? `以下是先前的結果。${modes('當時')}`
      : '相同的檔案與模式只會執行一次，以下是先前的結果。',
  }
}

const COLUMNS: TableColumnsType<ImportRowError> = [
  { title: '列號', dataIndex: 'row', width: '12%', align: 'right' },
  { title: '原因', dataIndex: 'reason', width: '20%', render: reasonName },
  { title: '說明', dataIndex: 'message', className: styles.breakable },
]
const TABLE_HEIGHT = 380

function ImportErrors({ job }: { job: ImportJobSummary }) {
  const { data, error, isFetching, refetch } = useQuery(importQuery(job.event_id, job.id))
  // 快取可能是執行期間的內容，此時還沒有錯誤列
  const errors = (data as ImportJob | undefined)?.finished_at ? data?.errors : undefined
  const isPartial = errors !== undefined && errors.length < job.error_count
  return (
    <div className={styles.block}>
      <div className={styles.caption}>
        <h3>錯誤列</h3>
        <span className={ui.secondary}>
          共 {formatNumber(job.error_count)} 列
          {isPartial &&
            `，這裡依列號顯示前 ${formatNumber(errors.length)} 筆，可捲動查看。完整內容請下載錯誤報告`}
          。
          {job.file_name.toLowerCase().endsWith('.json')
            ? '列號為資料的順序，從 1 起算。'
            : '列號為檔案中的行號，標題列是第 1 行。'}
        </span>
      </div>
      {errors ? (
        <Table
          rowKey="row"
          size="middle"
          className={ui.number}
          columns={COLUMNS}
          dataSource={errors}
          pagination={false}
          scroll={{ y: TABLE_HEIGHT }}
        />
      ) : error ? (
        <>
          <ErrorNotice error={error} />
          <Button className={styles.centered} loading={isFetching} onClick={() => void refetch()}>
            重新取得錯誤列
          </Button>
        </>
      ) : (
        <Spin aria-label="正在取得錯誤列" />
      )}
    </div>
  )
}
