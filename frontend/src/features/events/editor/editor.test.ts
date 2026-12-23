import { expect, test } from 'vitest'

import type { EventContent } from '@/api/types'

import { changesOf, editorReducer, isDirty, openEditor, type EditorState } from './editor'
import { EMPTY_VALUES, placeErrors, validate, valuesOf, type EventValues } from './values'

const EVENT: EventContent = {
  id: 2,
  title: '新年爵士夜',
  description: '第一行\r\n第二行',
  category: '演唱會',
  venue: '範例音樂廳',
  status: 'draft',
  sale_status: 'not_published',
  sale_starts_at: '2040-01-05T04:00:30.123456Z',
  sale_ends_at: '2040-01-20T10:00:00Z',
  zones: [
    { zone_code: 'A', price: 2800 },
    { zone_code: 'B', price: 1800 },
  ],
  version: 1,
  created_by: 2,
  created_at: '2039-01-01T00:00:00Z',
}
const VALUES = valuesOf(EVENT)
const edit = (values: Partial<EventValues>, state = openEditor(EVENT)) =>
  editorReducer(state, { type: 'changed', values })
const edited = (state: EditorState) => Object.keys(changesOf(state, EVENT)).sort()

test('只有空白、換行格式、秒數或區域的順序不同時，不算修改', () => {
  expect(isDirty(edit({ title: ' 新年爵士夜 ', description: '第一行\n第二行\n' }))).toBe(false)
  expect(isDirty(edit({ sale_starts_at: '2040-01-05T04:00:00.000Z' }))).toBe(false)
  expect(isDirty(edit({ zones: VALUES.zones.toReversed() }))).toBe(false)
  expect(isDirty(edit({ zones: [...VALUES.zones, { key: 9, zone_code: '', price: null }] }))).toBe(true)
  expect(edited(edit({ sale_starts_at: '2040-01-05T04:01:00.000Z' }))).toEqual([
    'sale_starts_at',
    'version',
  ])
})

test('載入最新版本時，與對方相同的修改不需要再套用', () => {
  const state = edit({ title: '相同的標題', venue: '我的場地' })
  const latest = { ...EVENT, title: '相同的標題', version: 2 }
  const loaded = editorReducer(state, { type: 'loaded', event: latest })
  expect(loaded.original).toEqual({ venue: '我的場地' })
  expect(loaded.base?.version).toBe(2)
  expect(isDirty(loaded)).toBe(false)
})

test('載入最新版本之後直接修改的內容，再次衝突時取代先前的輸入', () => {
  const first = editorReducer(edit({ title: '第一次', venue: '我的場地' }), {
    type: 'loaded',
    event: { ...EVENT, title: '對方', version: 2 },
  })
  const second = editorReducer(edit({ title: '第二次' }, first), {
    type: 'loaded',
    event: { ...EVENT, title: '對方', version: 3 },
  })
  expect(second.original).toEqual({ title: '第二次', venue: '我的場地' })
})

test('對方已發布時，區域與時間的輸入不可套用並說明', () => {
  const state = edit({ title: '我的', zones: [{ key: 0, zone_code: 'Z', price: 1 }] })
  const loaded = editorReducer(state, {
    type: 'loaded',
    event: { ...EVENT, status: 'published', version: 2 },
  })
  expect(loaded.original).toEqual({ title: '我的' })
  expect(loaded.notice).toEqual({ kind: 'latest', isDropped: true })
})

test('較舊的查詢結果不會取代目前的版本', () => {
  const state = openEditor({ ...EVENT, version: 3 })
  expect(editorReducer(state, { type: 'fetched', event: { ...EVENT, version: 2 } })).toBe(state)
  const discarded = editorReducer(edit({ title: 'x' }, state), {
    type: 'discarded',
    latest: { ...EVENT, version: 2 },
  })
  expect(discarded.base?.version).toBe(3)
})

test('長度以字元計算，並檢查各欄位的上限', () => {
  const check = (values: Partial<EventValues>) => validate({ ...VALUES, ...values }, EVENT)
  expect(check({})).toBeNull()
  expect(check({ title: '😀'.repeat(200) })).toBeNull()
  expect(check({ title: '😀'.repeat(201) })?.title).toBe('最多 200 個字元')
  expect(check({ venue: 'x'.repeat(201), category: 'x'.repeat(51) })).toMatchObject({
    venue: '最多 200 個字元',
    category: '最多 50 個字元',
  })
  expect(check({ description: 'x'.repeat(5001) })?.description).toBe('最多 5000 個字元')
  expect(check({ zones: [] })?.zones).toBe('至少需要 1 個區域')
  const zones = (count: number) =>
    Array.from({ length: count }, (_, key) => ({ key, zone_code: `${key}`, price: 0 }))
  expect(check({ zones: zones(100) })).toBeNull()
  expect(check({ zones: zones(101) })?.zones).toBe('最多 100 個區域')
})

test.each([
  [0, true],
  [10_000_000, true],
  [10_000_001, false],
  [-1, false],
  [99.5, false],
  [null, false],
])('票價 %s 是否可用：%s', (price, isValid) => {
  const errors = validate({ ...VALUES, zones: [{ key: 7, zone_code: 'a', price }] }, EVENT)
  expect(errors === null).toBe(isValid)
  if (!isValid) expect(errors?.rows[7]?.price).toBe('請輸入 0～10,000,000 的整數')
})

test('區域代碼區分大小寫', () => {
  const zones = [
    { key: 0, zone_code: 'a', price: 0 },
    { key: 1, zone_code: 'A', price: 0 },
  ]
  expect(validate({ ...VALUES, zones }, EVENT)).toBeNull()
})

test('索引超出範圍的區域錯誤仍會顯示', () => {
  const { errors, others } = placeErrors([{ field: 'zones.5.price', message: 'x' }], EMPTY_VALUES.zones)
  expect(errors).toEqual({ rows: {} })
  expect(others).toEqual(['zones.5.price：x'])
})
