import { LockOutlined } from '@ant-design/icons'
import { Button, Input } from 'antd'
import type { Dispatch, ReactNode } from 'react'

import { formatNumber } from '@/shared/format'

import { CategoryInput } from './CategoryInput'
import { DateTimeInput, formatInputTime } from './DateTimeInput'
import type { EditorAction, EditorState } from './editor'
import styles from './EventForm.module.css'
import {
  FIELD_LABELS,
  isLockedField,
  MAX_ZONES,
  type EventValues,
  type FieldName,
  type ZoneRow,
} from './values'
import { ZoneInputs } from './ZoneInputs'

interface EventFieldsProps {
  state: EditorState
  dispatch: Dispatch<EditorAction>
  /** 送出期間不可修改，否則回應的欄位錯誤會對應到錯誤的區域，成功後也會遺失輸入。 */
  isDisabled: boolean
}

/** 同一頁只有一個表單，因此可由其他區塊以固定的 id 移到輸入框。 */
export const inputId = (field: FieldName) => `event-${field}`

/** 活動內容的輸入框，建立與管理共用。 */
export function EventFields({ state, dispatch, isDisabled }: EventFieldsProps) {
  const { base, values, errors } = state
  const isLocked = isLockedField(base, 'zones')
  const change = (changed: Partial<EventValues>) => dispatch({ type: 'changed', values: changed })
  const original = (field: FieldName) => (
    <OriginalInput state={state} field={field} isDisabled={isDisabled} dispatch={dispatch} />
  )
  const field = (name: Exclude<FieldName, 'zones'>) => ({
    id: inputId(name),
    label: FIELD_LABELS[name],
    error: errors[name],
    original: original(name),
  })

  return (
    <div className={styles.columns}>
      <div className={styles.column}>
        <Field {...field('title')}>
          {(control) => (
            <Input
              {...control}
              value={values.title}
              disabled={isDisabled}
              placeholder="例如：冬日星光演唱會"
              onChange={(event) => change({ title: event.target.value })}
            />
          )}
        </Field>
        <div className={styles.pair}>
          <Field {...field('category')}>
            {(control) => (
              <CategoryInput
                {...control}
                value={values.category}
                disabled={isDisabled}
                onChange={(category) => change({ category })}
              />
            )}
          </Field>
          <Field {...field('venue')}>
            {(control) => (
              <Input
                {...control}
                value={values.venue}
                disabled={isDisabled}
                placeholder="例如：範例體育館"
                onChange={(event) => change({ venue: event.target.value })}
              />
            )}
          </Field>
        </div>
        <Field {...field('description')}>
          {(control) => (
            <Input.TextArea
              {...control}
              className={styles.description}
              value={values.description}
              disabled={isDisabled}
              placeholder="顯示在活動頁，最多 5,000 字"
              onChange={(event) => change({ description: event.target.value })}
            />
          )}
        </Field>
      </div>
      <div className={styles.column}>
        {isLocked && (
          <div className={styles.locked}>
            <LockOutlined aria-hidden />
            活動已發布，售票時間與區域不能修改。
          </div>
        )}
        <div className={styles.pair}>
          <Field {...field('sale_starts_at')}>
            {(control) => (
              <DateTimeInput
                {...control}
                value={values.sale_starts_at}
                disabled={isDisabled || isLocked}
                onChange={(sale_starts_at) => change({ sale_starts_at })}
              />
            )}
          </Field>
          <Field {...field('sale_ends_at')}>
            {(control) => (
              <DateTimeInput
                {...control}
                value={values.sale_ends_at}
                disabled={isDisabled || isLocked}
                onChange={(sale_ends_at) => change({ sale_ends_at })}
              />
            )}
          </Field>
        </div>
        <div role="group" aria-label="區域與票價" className={styles.zones}>
          <div className={styles.zone} aria-hidden>
            <span>區域代碼</span>
            <span>票價（NT$）</span>
          </div>
          {values.zones.map((zone, index) => (
            <ZoneInputs
              key={zone.key}
              zone={zone}
              number={index + 1}
              errors={errors.rows[zone.key]}
              isDisabled={isDisabled || isLocked}
              isRemovable={!isLocked}
              dispatch={dispatch}
            />
          ))}
          {errors.zones && (
            <span role="alert" className={styles.error}>
              {errors.zones}
            </span>
          )}
          {original('zones')}
          {!isLocked && (
            <Button
              type="dashed"
              className={styles.add}
              disabled={isDisabled || values.zones.length >= MAX_ZONES}
              onClick={() => dispatch({ type: 'zoneAdded' })}
            >
              新增區域
            </Button>
          )}
        </div>
      </div>
    </div>
  )
}

interface FieldProps {
  id: string
  label: string
  error: string | undefined
  original: ReactNode
  children: (control: {
    id: string
    status: 'error' | undefined
    'aria-describedby': string | undefined
  }) => ReactNode
}

function Field({ id, label, error, original, children }: FieldProps) {
  const errorId = `${id}-error`
  return (
    <div className={styles.field}>
      <label htmlFor={id}>{label}</label>
      {children({
        id,
        status: error ? 'error' : undefined,
        'aria-describedby': error ? errorId : undefined,
      })}
      {error && (
        <span id={errorId} role="alert" className={styles.error}>
          {error}
        </span>
      )}
      {original}
    </div>
  )
}

interface OriginalInputProps extends EventFieldsProps {
  field: FieldName
}

/** 載入最新版本之前的輸入（U19）。 */
function OriginalInput({ state, field, dispatch, isDisabled }: OriginalInputProps) {
  const text = describeInput(field, state.original)
  if (text === null) return null
  return (
    <div className={styles.original}>
      <span>你原本的輸入：{text || '（空白）'}</span>
      <button
        type="button"
        aria-label={`套用原本的${FIELD_LABELS[field]}`}
        disabled={isDisabled}
        onClick={() => dispatch({ type: 'applied', field })}
      >
        套用
      </button>
    </div>
  )
}

function describeInput(field: FieldName, values: Partial<EventValues>): string | null {
  const value = values[field]
  if (value === undefined) return null
  if (value === null) return ''
  if (typeof value !== 'string') return value.map(describeZone).join('、')
  return field === 'sale_starts_at' || field === 'sale_ends_at' ? formatInputTime(value) : value
}

const describeZone = ({ zone_code, price }: ZoneRow) =>
  `${zone_code.trim() || '（未填代碼）'} ${describePrice(price)}`

const describePrice = (price: ZoneRow['price']) =>
  typeof price === 'number' ? formatNumber(price) : (price ?? '（未填票價）')
