import { Spin } from 'antd'
import { useEffect, useRef, useState, type Ref } from 'react'

import { fieldErrors, hasCode, isSystemError } from '@/api/errors'
import type { EventContent, ImportJobSummary, ImportMode } from '@/api/types'
import { ErrorNotice, NoticeBox } from '@/shared/errors/NoticeBox'
import type { Notice } from '@/shared/errors/messages'
import ui from '@/shared/ui.module.css'

import { checkFile, rejectedFile } from './checkFile'
import { ImportForm } from './ImportForm'
import { ImportHistory } from './ImportHistory'
import { ImportResult } from './ImportResult'
import styles from './ImportSection.module.css'
import { isUnfinished } from './importState'
import { FILE_UNREADABLE, useCreateImport, useImports } from './queries'

/** 使用者要查看的匯入。 */
interface Selection {
  job: ImportJobSummary
  /** 上傳得到既有的 job 時，為這次選擇的模式。 */
  requestedMode?: ImportMode
  /** 選擇時最新且已結束的 job。之後開始或結束的匯入仍須顯示。 */
  seenId: number | undefined
}

interface ImportSectionProps {
  /** 目前已儲存的活動，不包含表單中的輸入。 */
  event: EventContent
  hasUnsavedZones: boolean
  headingRef: Ref<HTMLHeadingElement>
}

export function ImportSection({ event, hasUnsavedZones, headingRef }: ImportSectionProps) {
  const { list, jobs } = useImports(event.id)
  const upload = useCreateImport(event.id)
  const [file, setFile] = useState<File | null>(null)
  const [mode, setMode] = useState<ImportMode>('all_or_nothing')
  const [rejection, setRejection] = useState<Notice | null>(null)
  const [selection, setSelection] = useState<Selection | null>(null)
  const sectionRef = useRef<HTMLElement>(null)
  const resultRef = useRef<HTMLElement>(null)

  const canImport = event.status === 'draft'
  const latest = jobs?.[0]
  // 一次只有一個匯入，且一定是最新的
  const isImporting = latest !== undefined && isUnfinished(latest)
  const selected = selection && (jobs?.find(({ id }) => id === selection.job.id) ?? selection.job)
  const showsLatest =
    latest !== undefined &&
    latest.id !== selected?.id &&
    (selection ? latest.id !== selection.seenId : canImport)

  useEffect(() => {
    // 上傳需要一段時間，期間可能已在編輯活動內容，此時不移走 focus
    const { activeElement, body } = document
    const isElsewhere = activeElement !== body && !sectionRef.current?.contains(activeElement)
    // 結果在表單與紀錄的上方，可能不在畫面內；上傳後原本的按鈕也會消失
    if (selection && !isElsewhere) resultRef.current?.focus()
  }, [selection])

  const pick = (picked: File | null) => {
    upload.reset()
    const problem = picked && checkFile(picked)
    setRejection(problem)
    // 不保留先前選擇的檔案，否則會誤以為上傳的是這次選擇的
    setFile(problem ? null : picked)
  }
  const submit = () => {
    if (!file) return
    setRejection(null)
    upload.run(
      { file, mode },
      {
        onSuccess: ({ job, isNew }) => {
          setFile(null)
          setSelection({
            job,
            requestedMode: isNew ? undefined : mode,
            seenId: isNew ? job.id : finishedId(latest),
          })
        },
        onError: (error) => {
          if (hasCode(error, FILE_UNREADABLE)) setFile(null)
        },
      },
    )
  }

  // 上傳途中得知其他匯入時不隱藏表單
  const showsForm = canImport && (upload.isPending || !isImporting)
  const uploadError = upload.error && (
    <UploadError
      error={upload.error}
      isImporting={isImporting}
      // 沒有收到回應時，進行中的可能就是這個檔案，重送才能確認
      onRetry={file && (!isImporting || isSystemError(upload.error)) ? submit : undefined}
    />
  )
  return (
    <section ref={sectionRef} className={`${ui.card} ${styles.section}`}>
      <h2 ref={headingRef} tabIndex={-1}>
        座位匯入
      </h2>
      {!canImport && (
        <>
          <div role="status" className={styles.locked}>
            活動已發布，不能再匯入座位。
          </div>
          {/* 其他錯誤都在說明如何再試，發布後已不適用 */}
          {hasCode(upload.error, 'event_already_published') && uploadError}
        </>
      )}
      {!list.isFetched ? (
        <Spin aria-label="正在取得匯入紀錄" />
      ) : (
        <>
          {showsLatest && <ImportResult key={latest.id} job={latest} canImport={canImport} />}
          {selected && (
            <ImportResult
              key={selected.id}
              ref={resultRef}
              job={selected}
              canImport={canImport}
              requestedMode={selection.requestedMode}
            />
          )}
          {canImport && (
            <div
              className={`${styles.upload} ${showsLatest || selected ? styles.separated : ''}`}
            >
              {(showsLatest || selected) && <h3>上傳新的檔案</h3>}
              {rejection && <NoticeBox notice={rejection} />}
              {uploadError}
              {showsForm ? (
                <ImportForm
                  file={file}
                  mode={mode}
                  zones={event.zones}
                  hasUnsavedZones={hasUnsavedZones}
                  isUploading={upload.isPending}
                  onPick={pick}
                  onModeChange={setMode}
                  onSubmit={submit}
                />
              ) : (
                <span className={ui.secondary}>
                  目前的匯入結束後，才能開始下一個匯入。進度顯示在上方。
                </span>
              )}
            </div>
          )}
          {/* 第一次匯入之前不顯示空的表格 */}
          {(!canImport || jobs?.length !== 0 || list.error) && (
            <ImportHistory
              list={list}
              jobs={jobs}
              shownIds={[...(showsLatest ? [latest.id] : []), ...(selected ? [selected.id] : [])]}
              onView={(job) => setSelection({ job, seenId: finishedId(latest) })}
            />
          )}
        </>
      )}
    </section>
  )
}

const finishedId = (job: ImportJobSummary | undefined) =>
  job && !isUnfinished(job) ? job.id : undefined

interface UploadErrorProps {
  error: Error
  isImporting: boolean
  onRetry: (() => void) | undefined
}

function UploadError({ error, isImporting, onRetry }: UploadErrorProps) {
  const retry = onRetry && (
    <button type="button" onClick={onRetry}>
      再試一次
    </button>
  )
  if (isSystemError(error)) {
    return (
      <ErrorNotice error={error}>
        <span>檔案可能已經收到。以相同的檔案再試一次即可確認，不會重複匯入。</span>
        {retry}
      </ErrorNotice>
    )
  }
  if (hasCode(error, 'too_many_uploads')) return <ErrorNotice error={error}>{retry}</ErrorNotice>
  if (hasCode(error, 'import_in_progress')) {
    return (
      <NoticeBox
        notice={{
          tone: 'warning',
          title: '已有另一個匯入，這次沒有開始',
          body: isImporting
            ? '上方是進行中的匯入。結束後可以用你選擇的檔案再試一次。'
            : '你選擇的檔案尚未匯入，請再試一次。',
        }}
      >
        {retry}
      </NoticeBox>
    )
  }
  const notice = describeRejection(error)
  return notice ? <NoticeBox notice={notice} /> : <ErrorNotice error={error} />
}

function describeRejection(error: Error): Notice | null {
  if (hasCode(error, FILE_UNREADABLE)) {
    return rejectedFile('選擇之後，檔案已被修改、移動或刪除。請重新選擇檔案。')
  }
  if (hasCode(error, 'not_found')) {
    return {
      tone: 'error',
      title: '找不到這場活動',
      body: '活動可能已被刪除，因此沒有匯入座位。',
    }
  }
  const messages = fieldErrors(error).map(({ message }) => message)
  return messages.length > 0 ? rejectedFile(`${messages.join('；')}。`) : null
}
