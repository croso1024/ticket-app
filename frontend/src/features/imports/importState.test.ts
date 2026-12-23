import { expect, test } from 'vitest'

import { MAX_FILE_BYTES, uploadTimeout } from '@/api/imports'
import type { ImportJobSummary } from '@/api/types'

import { checkFile } from './checkFile'
import { describeJob, importPercent, reasonName, tagOf } from './importState'

const JOB: ImportJobSummary = {
  id: 1,
  event_id: 2,
  file_name: 'seats.csv',
  mode: 'all_or_nothing',
  status: 'succeeded',
  phase: null,
  total_rows: 200,
  processed_rows: 200,
  imported_count: 200,
  error_count: 0,
  failure_reason: null,
  created_at: '2040-01-05T04:00:00Z',
  started_at: '2040-01-05T04:00:01Z',
  finished_at: '2040-01-05T04:00:02Z',
}
const job = (fields: Partial<ImportJobSummary>) => ({ ...JOB, ...fields })

/** 不實際產生內容，只回報大小。 */
function fileOf(name: string, size = 10) {
  const file = new File(['x'], name)
  Object.defineProperty(file, 'size', { value: size })
  return file
}

test.each(['seats.csv', 'SEATS.JSON', ' seats.csv ', '.csv', '座位 "1" & <b>.Csv'])(
  '選檔時接受 %s',
  (name) => {
    expect(checkFile(fileOf(name))).toBeNull()
  },
)

test('選檔時接受空檔案與剛好 20MB 的檔案，由後端判斷內容', () => {
  expect(MAX_FILE_BYTES).toBe(20_971_520)
  expect(checkFile(fileOf('seats.csv', 0))).toBeNull()
  expect(checkFile(fileOf('seats.csv', 20_971_520))).toBeNull()
  expect(checkFile(fileOf('seats.csv', 20_971_521))?.title).toBe('檔案超過 20MB')
})

test.each(['seats.xlsx', 'seats', 'seats.csv.zip', 'csv'])('選檔時拒絕 %s', (name) => {
  expect(checkFile(fileOf(name))?.body).toBe('副檔名必須是 .csv 或 .json。')
})

test('上傳的時間上限依檔案大小增加，且比 Gateway 等待 API 的 60 秒長', () => {
  expect(uploadTimeout(0)).toBe(60_000)
  expect(uploadTimeout(64 * 1024)).toBe(61_000)
  expect(uploadTimeout(MAX_FILE_BYTES)).toBe(380_000)
})

test('只有寫入階段有百分比，寫入完成前不顯示 100%', () => {
  const running = { status: 'running', phase: 'writing' } as const
  expect(importPercent(job({ ...running, processed_rows: 0 }))).toBe(0)
  expect(importPercent(job({ ...running, processed_rows: 199 }))).toBe(99)
  expect(
    importPercent(job({ status: 'running', phase: 'validating', total_rows: null })),
  ).toBeNull()
  expect(importPercent(JOB)).toBeNull()
})

test('未知的錯誤原因仍顯示代碼', () => {
  expect(reasonName('unknown_zone')).toBe('區域不存在')
  expect(reasonName('new_reason')).toBe('其他（new_reason）')
  expect(reasonName('constructor')).toBe('其他（constructor）')
})

const SKIP = { mode: 'skip_invalid' } as const
const FAILED = { status: 'failed', imported_count: 0 } as const
const NOT_CHECKED = { ...FAILED, total_rows: null, processed_rows: 0 } as const

test.each([
  ['等待中', '等待匯入', { status: 'pending', total_rows: null }],
  ['匯入中', '正在檢查檔案', { status: 'running', phase: 'validating', total_rows: null }],
  ['匯入中', '正在寫入座位', { status: 'running', phase: 'writing' }],
  ['完成', '匯入完成', {}],
  ['完成，有略過', '匯入完成，略過 1,250 列', { ...SKIP, error_count: 1250 }],
  ['完成，有略過', '沒有寫入任何座位', { ...SKIP, error_count: 200, imported_count: 0 }],
  [
    '失敗',
    '匯入失敗，沒有寫入任何座位',
    { ...FAILED, error_count: 3, failure_reason: 'invalid_rows' },
  ],
  ['失敗', '無法讀取檔案', { ...NOT_CHECKED, failure_reason: 'invalid_file' }],
  ['失敗', '檔案超過 100,000 列', { ...NOT_CHECKED, failure_reason: 'too_many_rows' }],
  ['失敗', '系統發生錯誤，匯入沒有完成', { ...NOT_CHECKED, failure_reason: 'internal_error' }],
  ['失敗', '匯入失敗', { ...NOT_CHECKED, failure_reason: 'new_reason' as never }],
] satisfies [string, string, Partial<ImportJobSummary>][])('%s：%s', (tag, title, fields) => {
  expect(tagOf(job(fields)).name).toBe(tag)
  expect(describeJob(job(fields), true).title).toBe(title)
})

test('已發布時不建議再匯入', () => {
  const failed = job({ ...NOT_CHECKED, failure_reason: 'too_many_rows' })
  expect(describeJob(failed, true).body).toBe('沒有寫入任何座位。請拆成多個檔案，依序匯入。')
  expect(describeJob(failed, false).body).toBe('沒有寫入任何座位。')
  expect(describeJob(JOB, false).body).toBe('')
})
