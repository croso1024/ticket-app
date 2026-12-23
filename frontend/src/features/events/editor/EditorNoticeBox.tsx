import { ApiError, hasCode } from '@/api/errors'
import { ErrorNotice, NoticeBox } from '@/shared/errors/NoticeBox'
import { describeError, type Notice } from '@/shared/errors/messages'

import { isDirty, type EditorNotice, type EditorState } from './editor'
import styles from './EventForm.module.css'

interface EditorNoticeBoxProps {
  state: EditorState
  isLoading: boolean
  loadError: Error | null
  onViewLatest: () => void
  onViewImport: () => void
}

/** 管理頁的提示。衝突時由使用者決定何時載入最新版本（U19）。 */
export function EditorNoticeBox({
  state,
  isLoading,
  loadError,
  onViewLatest,
  onViewImport,
}: EditorNoticeBoxProps) {
  const { notice } = state
  if (notice === null || notice.kind === 'unknown') return null
  if (notice.kind === 'failed') return <FailedNotice notice={notice} onViewImport={onViewImport} />

  const isStale = notice.kind === 'conflict' || (notice.kind === 'published' && notice.hasOthers)
  return (
    <>
      <NoticeBox notice={describe(notice, state)}>
        {isStale && (
          <button type="button" disabled={isLoading} onClick={onViewLatest}>
            {isLoading ? '載入中…' : '查看最新版本'}
          </button>
        )}
      </NoticeBox>
      {isStale && loadError && <LatestError error={loadError} />}
    </>
  )
}

interface FailedNoticeProps {
  notice: Extract<EditorNotice, { kind: 'failed' }>
  /** 建立活動時還沒有匯入，因此不提供。 */
  onViewImport?: () => void
}

/** 後端拒絕的原因，以及沒有對應輸入框的欄位錯誤。 */
export function FailedNotice({ notice, onViewImport }: FailedNoticeProps) {
  if (hasCode(notice.error, 'not_found')) return <LatestError error={notice.error} />
  return (
    <ErrorNotice error={notice.error}>
      {notice.others.length > 0 && (
        <ul className={styles.others}>
          {notice.others.map((message) => (
            <li key={message}>{message}</li>
          ))}
        </ul>
      )}
      {onViewImport && hasCode(notice.error, 'import_in_progress') && (
        <button type="button" onClick={onViewImport}>
          查看匯入進度
        </button>
      )}
    </ErrorNotice>
  )
}

/** 無法取得最新版本。活動已不存在時保留頁面，讓使用者可以複製輸入的內容。 */
function LatestError({ error }: { error: unknown }) {
  if (!hasCode(error, 'not_found')) return <ErrorNotice error={error} />
  return (
    <NoticeBox
      notice={{
        tone: 'error',
        title: '找不到這場活動',
        body: '活動可能已被刪除，因此無法儲存你的內容。',
      }}
    />
  )
}

function describe(
  notice: Exclude<EditorNotice, { kind: 'failed' | 'unknown' }>,
  state: EditorState,
): Notice {
  const { base, original } = state
  const conflict = describeError(new ApiError('version_conflict'))
  if (notice.kind === 'conflict') return conflict
  if (notice.kind === 'unexpected') {
    return {
      tone: 'warning',
      title: '活動已發布，但內容與你確認的不同',
      body: '在你確認之後，活動又被其他人修改。以下為目前的內容，請重新確認。',
    }
  }
  if (notice.kind === 'published') {
    let body = '你對區域與售票時間的修改沒有儲存，已換成發布時的內容。'
    if (notice.hasOthers) {
      body =
        '你的內容尚未儲存。區域與售票時間已換成發布時的內容；其他欄位請先查看最新版本，再重新套用。'
    }
    // 無法取得發布的內容，畫面仍是原本的輸入
    if (base?.status !== 'published') body = conflict.body
    return { ...describeError(new ApiError('event_already_published')), body }
  }
  let body = '目前顯示的是最新的內容，請確認後再繼續。'
  if (Object.keys(original).length > 0) {
    body = '你修改過的欄位列出原本的輸入，需要的請按「套用」或自行修改，再重新儲存。'
  } else if (isDirty(state)) {
    body = '表單中有尚未儲存的變更，請確認後再儲存。'
  }
  const dropped = notice.isDropped ? '活動已發布，因此你對區域與售票時間的修改無法套用。' : ''
  return { tone: 'info', title: '已載入最新版本', body: body + dropped }
}
