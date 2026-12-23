import { hasCode } from '@/api/errors'
import type { ImportJobSummary, ImportMode, ImportRowError } from '@/api/types'
import { formatNumber } from '@/shared/format'
import type { TagColor } from '@/shared/StatusTag'

export const MODE_NAMES: Record<ImportMode, string> = {
  all_or_nothing: '全部成功才寫入',
  skip_invalid: '略過有錯誤的列',
}

const REASONS: Record<ImportRowError['reason'], string> = {
  missing_field: '缺少欄位',
  invalid_value: '內容錯誤',
  unknown_zone: '區域不存在',
  duplicate_in_file: '檔案內重複',
  existing_seat: '座位已存在',
}

/** 原因可能隨功能增加，未知時仍顯示代碼，才能與錯誤報告對照。 */
export const reasonName = (reason: string) =>
  Object.hasOwn(REASONS, reason) ? REASONS[reason as keyof typeof REASONS] : `其他（${reason}）`

export const isUnfinished = ({ status }: ImportJobSummary) =>
  status === 'pending' || status === 'running'

/** 無條件捨去，因此寫入完成前不會顯示 100%。檢查階段還不知道總數，為 `null`。 */
export const importPercent = ({ phase, processed_rows, total_rows }: ImportJobSummary) =>
  phase === 'writing' && total_rows ? Math.floor((processed_rows / total_rows) * 100) : null

export function tagOf(job: ImportJobSummary): { color: TagColor; name: string } {
  if (job.status === 'pending') return { color: 'grey', name: '等待中' }
  if (job.status === 'running') return { color: 'blue', name: '匯入中' }
  if (job.status === 'failed') return { color: 'red', name: '失敗' }
  return job.error_count > 0
    ? { color: 'orange', name: '完成，有略過' }
    : { color: 'green', name: '完成' }
}

/** 檔案無法解析時沒有檢查各列，不可顯示為 0。 */
export const hasCheckedRows = (job: ImportJobSummary) =>
  !isUnfinished(job) && job.total_rows !== null

export interface JobSummary {
  tone: 'grey' | 'blue' | 'green' | 'orange' | 'red'
  title: string
  stats: { label: string; value: number }[]
  body: string
}

/**
 * 進度與結果的文字。`canImport` 為 `false` 代表活動已發布，不可建議再匯入。
 * `isRepeated` 代表這是上傳相同的檔案時，得到的既有結果。
 */
export function describeJob(
  job: ImportJobSummary,
  canImport: boolean,
  isRepeated = false,
): JobSummary {
  const { imported_count, error_count, total_rows, processed_rows } = job
  const advice = (text: string) => (canImport ? text : '')
  const imported = { label: '已寫入座位', value: imported_count }

  if (job.status === 'pending') {
    return {
      tone: 'grey',
      title: '等待匯入',
      stats: [],
      body: '已收到檔案，輪到時會自動開始。離開此頁不影響匯入。',
    }
  }
  if (job.status === 'running') {
    if (job.phase !== 'writing') {
      const checked = processed_rows > 0 ? `已檢查 ${formatNumber(processed_rows)} 列，` : ''
      return {
        tone: 'blue',
        title: '正在檢查檔案',
        stats: [],
        body: `${checked}全部檢查完才會開始寫入。離開此頁不影響匯入。`,
      }
    }
    const skipped = job.mode === 'skip_invalid' ? '略過的列不計入進度，因此可能不到 100% 就完成。' : ''
    return {
      tone: 'blue',
      title: '正在寫入座位',
      stats: [],
      body: `離開此頁不影響匯入。進度偶爾會從頭計算，不影響結果。${skipped}`,
    }
  }
  if (job.status === 'succeeded') {
    if (error_count === 0) {
      return {
        tone: 'green',
        title: '匯入完成',
        stats: [imported, { label: '錯誤列', value: 0 }],
        body: advice(
          isRepeated
            ? '要補上其他座位，請上傳內容不同的檔案。'
            : '確認活動內容後即可發布。發布後不能再匯入座位。',
        ),
      }
    }
    const stats = [imported, { label: '略過的錯誤列', value: error_count }]
    return imported_count > 0
      ? {
          tone: 'orange',
          title: `匯入完成，略過 ${formatNumber(error_count)} 列`,
          stats,
          body: advice('修正錯誤報告中的列，另存成新檔案後即可補匯入。'),
        }
      : {
          tone: 'orange',
          title: '沒有寫入任何座位',
          stats,
          body: '檔案中的每一列都有錯誤，已全部略過。',
        }
  }
  const failed = (title: string, next: string): JobSummary => ({
    tone: 'red',
    title,
    stats: [],
    body: `沒有寫入任何座位。${advice(next)}`,
  })
  switch (job.failure_reason) {
    case 'invalid_rows':
      return {
        tone: 'red',
        title: '匯入失敗，沒有寫入任何座位',
        stats: [
          { label: '檔案列數', value: total_rows ?? 0 },
          { label: '錯誤列', value: error_count },
        ],
        body: advice(`請修正檔案後重新上傳，或以相同檔案改選「${MODE_NAMES.skip_invalid}」。`),
      }
    case 'invalid_file':
      return {
        ...failed('無法讀取檔案', ''),
        body: '沒有寫入任何座位。CSV 必須是 UTF-8，第一列為標題列；JSON 必須是物件陣列。檔案至少要有一筆資料。',
      }
    case 'too_many_rows':
      return failed('檔案超過 100,000 列', '請拆成多個檔案，依序匯入。')
    case 'internal_error':
      return failed(
        '系統發生錯誤，匯入沒有完成',
        '請重新上傳相同的檔案；若持續發生，請聯絡管理員。',
      )
    default:
      return failed('匯入失敗', '請稍後重新上傳；若持續發生，請聯絡管理員。')
  }
}

/** 活動已被刪除，或失去管理權限。此時不再查詢。 */
export const isImportUnavailable = (error: unknown) => hasCode(error, 'forbidden', 'not_found')
