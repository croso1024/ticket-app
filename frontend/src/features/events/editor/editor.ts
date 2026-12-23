import type { EventChanges } from '@/api/events'
import { ApiError, fieldErrors, hasCode, isSystemError } from '@/api/errors'
import type { EventContent } from '@/api/types'

import {
  bodyOf,
  changedFields,
  DRAFT_ONLY_FIELDS,
  DUPLICATE_ZONE,
  EMPTY_VALUES,
  hasErrors,
  isLockedField,
  NO_ERRORS,
  pick,
  placeErrors,
  valuesOf,
  type EventValues,
  type FieldName,
  type FormErrors,
  type ZoneRow,
} from './values'

export type EditorNotice =
  /** `others` 為沒有對應輸入框的欄位錯誤。 */
  | { kind: 'failed'; error: unknown; others: string[] }
  /** 建立活動時不知道是否已經成功。 */
  | { kind: 'unknown' }
  | { kind: 'conflict' }
  /** 修改區域或時間時，對方已經發布。`hasOthers` 代表其他欄位仍有輸入。 */
  | { kind: 'published'; hasOthers: boolean }
  /** `isDropped` 代表活動已發布，區域或時間的輸入無法套用。 */
  | { kind: 'latest'; isDropped: boolean }
  /** 發布的不是使用者在確認視窗看到的版本。 */
  | { kind: 'unexpected' }

/**
 * 編輯中的活動。`base` 是輸入內容所依據的版本，與查詢的快取分開保存：
 * 儲存時送出它的 `version`，若隨背景的重新查詢更新，就會在使用者沒有看過的情況下蓋掉別人的修改。
 */
export interface EditorState {
  /** 建立活動時為 `null`。 */
  base: EventContent | null
  values: EventValues
  errors: FormErrors
  /** 載入最新版本之前的輸入，由使用者決定是否套用（U19）。 */
  original: Partial<EventValues>
  notice: EditorNotice | null
}

export type EditorAction =
  | { type: 'changed'; values: Partial<EventValues> }
  | { type: 'zoneChanged'; key: number; zone: Partial<Omit<ZoneRow, 'key'>> }
  | { type: 'zoneAdded' }
  | { type: 'zoneRemoved'; key: number }
  | { type: 'applied'; field: FieldName }
  | { type: 'discarded'; latest: EventContent }
  | { type: 'invalid'; errors: FormErrors }
  /** 後端拒絕或沒有回應。`latest` 為失敗之後重新取得的活動。 */
  | { type: 'rejected'; error: unknown; latest?: EventContent }
  | { type: 'acknowledged' }
  | { type: 'saved'; event: EventContent }
  /** `isAsConfirmed` 代表發布的就是使用者確認的版本。 */
  | { type: 'published'; event: EventContent; isAsConfirmed: boolean }
  /** 背景重新查詢的結果。 */
  | { type: 'fetched'; event: EventContent }
  /** 使用者要求查看最新版本。 */
  | { type: 'loaded'; event: EventContent }

export const newEditor = (): EditorState => ({
  base: null,
  values: EMPTY_VALUES,
  errors: NO_ERRORS,
  original: {},
  notice: null,
})

export const openEditor = (event: EventContent): EditorState => ({
  ...newEditor(),
  base: event,
  values: valuesOf(event),
})

const savedValues = ({ base }: EditorState) => (base ? valuesOf(base) : EMPTY_VALUES)
const editedFields = (state: EditorState) => changedFields(savedValues(state), state.values)

export const isDirty = (state: EditorState) => editedFields(state).length > 0
export const hasUnsavedZones = (state: EditorState) => editedFields(state).includes('zones')

/** 離開頁面時是否會遺失輸入，包含尚未決定是否套用的內容。 */
export const hasInput = (state: EditorState) =>
  isDirty(state) || Object.keys(state.original).length > 0

/** 尚未套用，且發布後無法再套用的輸入。 */
export const lostOnPublish = ({ original }: EditorState): FieldName[] =>
  DRAFT_ONLY_FIELDS.filter((field) => original[field] !== undefined)

/** 只包含有變更的欄位：匯入中或發布後，內容只要含有 `zones` 就會被拒絕。 */
export const changesOf = (state: EditorState, base: EventContent): EventChanges => ({
  version: base.version,
  ...pick(
    bodyOf(state.values),
    editedFields(state).filter((field) => !isLockedField(base, field)),
  ),
})

/** 換成最新的版本。尚未儲存的輸入移到 `original`，與最新版本相同或已不可修改的除外。 */
function rebase(state: EditorState, latest: EventContent): EditorState {
  const values = valuesOf(latest)
  const mine = { ...state.original, ...pick(state.values, editedFields(state)) }
  const differing = changedFields(values, { ...values, ...mine })
  return {
    base: latest,
    values,
    errors: NO_ERRORS,
    original: pick(
      mine as EventValues,
      differing.filter((field) => !isLockedField(latest, field)),
    ),
    notice: { kind: 'latest', isDropped: differing.some((field) => isLockedField(latest, field)) },
  }
}

/** 區域與時間換成發布的內容，其他欄位保留輸入與原本的 `version`，因此仍須先查看最新版本才能儲存。 */
function lock(state: EditorState, base: EventContent, latest: EventContent): EditorState {
  const { status, sale_status, sale_starts_at, sale_ends_at, zones } = latest
  const { original } = state
  const locked: EditorState = {
    ...state,
    base: { ...base, status, sale_status, sale_starts_at, sale_ends_at, zones },
    values: { ...state.values, ...pick(valuesOf(latest), ['sale_starts_at', 'sale_ends_at', 'zones']) },
    errors: NO_ERRORS,
    original: pick(
      original as EventValues,
      (Object.keys(original) as FieldName[]).filter((field) => !isLockedField(latest, field)),
    ),
  }
  const hasOthers = isDirty(locked)
  return {
    ...(hasOthers ? locked : rebase(locked, latest)),
    notice: { kind: 'published', hasOthers },
  }
}

function reject(state: EditorState, error: unknown, latest?: EventContent): EditorState {
  const { base } = state
  if (base === null && isSystemError(error)) return { ...state, notice: { kind: 'unknown' } }
  if (hasCode(error, 'version_conflict')) return { ...state, notice: { kind: 'conflict' } }
  if (base && hasCode(error, 'event_already_published')) {
    return latest?.status === 'published'
      ? lock(state, base, latest)
      : { ...state, notice: { kind: 'published', hasOthers: true } }
  }
  const { errors, others } = placeErrors(fieldErrors(error), state.values.zones)
  return { ...state, errors, notice: { kind: 'failed', error, others } }
}

function removeErrors(state: EditorState, errors: FormErrors): EditorState {
  const isFixed =
    state.notice?.kind === 'failed' &&
    hasCode(state.notice.error, 'validation_failed') &&
    state.notice.others.length === 0 &&
    !hasErrors(errors)
  return { ...state, errors, notice: isFixed ? null : state.notice }
}

/** 其他區域因為重複而標示的錯誤，在任何一個代碼改變後都可能不再成立。 */
const withoutDuplicates = (rows: FormErrors['rows']): FormErrors['rows'] =>
  Object.fromEntries(
    Object.entries(rows).map(([key, { zone_code, price }]) => [
      key,
      { price, ...(zone_code !== DUPLICATE_ZONE && { zone_code }) },
    ]),
  )

function changeZones(state: EditorState, zones: ZoneRow[], rows: FormErrors['rows']): EditorState {
  return removeErrors(
    { ...state, values: { ...state.values, zones } },
    { ...state.errors, zones: undefined, rows },
  )
}

function changeValues(state: EditorState, values: Partial<EventValues>): EditorState {
  const errors = { ...state.errors }
  for (const field of Object.keys(values) as FieldName[]) errors[field] = undefined
  // 「必須晚於開賣時間」可由任一個時間修正
  if ('sale_starts_at' in values || 'sale_ends_at' in values) {
    errors.sale_starts_at = undefined
    errors.sale_ends_at = undefined
  }
  if ('zones' in values) errors.rows = {}
  return removeErrors({ ...state, values: { ...state.values, ...values } }, errors)
}

export function editorReducer(state: EditorState, action: EditorAction): EditorState {
  const { zones } = state.values
  switch (action.type) {
    case 'changed':
      return changeValues(state, action.values)
    case 'zoneChanged': {
      const { key, zone } = action
      const rows = 'zone_code' in zone ? withoutDuplicates(state.errors.rows) : state.errors.rows
      const cleared = Object.fromEntries(Object.keys(zone).map((name) => [name, undefined]))
      return changeZones(
        state,
        zones.map((row) => (row.key === key ? { ...row, ...zone } : row)),
        { ...rows, [key]: { ...rows[key], ...cleared } },
      )
    }
    case 'zoneAdded': {
      const key = Math.max(-1, ...zones.map((row) => row.key)) + 1
      return changeZones(state, [...zones, { key, zone_code: '', price: null }], state.errors.rows)
    }
    case 'zoneRemoved': {
      const { [action.key]: _, ...rows } = withoutDuplicates(state.errors.rows)
      return changeZones(
        state,
        zones.filter((row) => row.key !== action.key),
        rows,
      )
    }
    case 'applied': {
      const { [action.field]: value, ...original } = state.original
      if (value === undefined) return state
      return changeValues({ ...state, original }, { [action.field]: value })
    }
    case 'discarded': {
      const { base } = state
      return openEditor(base && base.version >= action.latest.version ? base : action.latest)
    }
    case 'invalid':
      return {
        ...state,
        errors: action.errors,
        notice: { kind: 'failed', error: new ApiError('validation_failed'), others: [] },
      }
    case 'rejected':
      return reject(state, action.error, action.latest)
    case 'acknowledged':
      return { ...state, notice: null }
    case 'saved':
      return openEditor(action.event)
    case 'published': {
      const notice: EditorNotice | null = action.isAsConfirmed ? null : { kind: 'unexpected' }
      return { ...rebase(state, action.event), notice }
    }
    case 'loaded':
      return rebase(state, action.event)
    case 'fetched': {
      const { base, values } = state
      if (base === null || action.event.version <= base.version) return state
      // 有輸入時不更新，由儲存時的 version_conflict 處理。
      // 內容完全相同時例外：前一次儲存沒有收到回應，但其實已經成功
      const isSaved = changedFields(valuesOf(action.event), values).length === 0
      if (isDirty(state) && !isSaved) return state
      const next = rebase(state, action.event)
      return Object.keys(next.original).length > 0 ? next : { ...next, notice: null }
    }
  }
}
