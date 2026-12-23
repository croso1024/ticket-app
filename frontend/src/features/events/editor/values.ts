import type { EventBody } from '@/api/events'
import type { FieldError } from '@/api/errors'
import type { EventContent } from '@/api/types'

/** 表單中的一個區域。`key` 只在畫面使用，代碼可修改或重複，不能用來識別。 */
export interface ZoneRow {
  key: number
  zone_code: string
  /** 無法解析為數字時為輸入的文字，由 `validate` 提示。 */
  price: number | string | null
}

export interface EventValues {
  title: string
  description: string
  category: string
  venue: string
  sale_starts_at: string | null
  sale_ends_at: string | null
  zones: ZoneRow[]
}

export type FieldName = keyof EventValues
/** `zones` 為整個清單的錯誤，個別區域的錯誤在 `rows`，以 `key` 對應。 */
export type FormErrors = Partial<Record<FieldName, string>> & {
  rows: Record<number, { zone_code?: string; price?: string }>
}

export const FIELDS: readonly FieldName[] = [
  'title',
  'category',
  'venue',
  'description',
  'sale_starts_at',
  'sale_ends_at',
  'zones',
]

export const FIELD_LABELS: Record<FieldName, string> = {
  title: '標題',
  category: '分類',
  venue: '場地',
  description: '描述（選填）',
  sale_starts_at: '開賣時間',
  sale_ends_at: '售票結束時間',
  zones: '區域與票價',
}

/** 發布後不可修改（E1）。 */
export const DRAFT_ONLY_FIELDS: readonly FieldName[] = ['sale_starts_at', 'sale_ends_at', 'zones']
export const isLockedField = (event: Pick<EventContent, 'status'> | null, field: FieldName) =>
  event?.status === 'published' && DRAFT_ONLY_FIELDS.includes(field)

export const NO_ERRORS: FormErrors = { rows: {} }

export const EMPTY_VALUES: EventValues = {
  title: '',
  description: '',
  category: '',
  venue: '',
  sale_starts_at: null,
  sale_ends_at: null,
  zones: [{ key: 0, zone_code: '', price: null }],
}

export const valuesOf = (event: EventContent): EventValues => ({
  title: event.title,
  description: event.description,
  category: event.category,
  venue: event.venue,
  sale_starts_at: event.sale_starts_at,
  sale_ends_at: event.sale_ends_at,
  zones: event.zones.map((zone, key) => ({ key, ...zone })),
})

// 後端會移除前後的空白；輸入框的換行一律為 \n
const plain = (text: string) => text.replaceAll('\r\n', '\n').trim()
// 畫面只顯示到分鐘，原有的秒數不算修改，否則會在使用者不知情時截斷
const minuteOf = (time: string | null) =>
  time === null ? null : Math.floor(Date.parse(time) / 60_000)
// 後端以代碼對應既有的區域，不理會順序（E14）
const zonesText = (zones: ZoneRow[]) =>
  JSON.stringify(zones.map(({ zone_code, price }) => `${plain(zone_code)}\n${price}`).sort())

function isSame(field: FieldName, a: EventValues, b: EventValues): boolean {
  if (field === 'zones') return zonesText(a.zones) === zonesText(b.zones)
  if (field === 'sale_starts_at' || field === 'sale_ends_at') {
    return minuteOf(a[field]) === minuteOf(b[field])
  }
  return plain(a[field]) === plain(b[field])
}

export const changedFields = (from: EventValues, to: EventValues): FieldName[] =>
  FIELDS.filter((field) => !isSame(field, from, to))

/** 送出的內容。必須先通過 `validate`。 */
export const bodyOf = (values: EventValues): EventBody => ({
  title: plain(values.title),
  description: plain(values.description),
  category: plain(values.category),
  venue: plain(values.venue),
  sale_starts_at: values.sale_starts_at ?? '',
  sale_ends_at: values.sale_ends_at ?? '',
  zones: values.zones.map(({ zone_code, price }) => ({
    zone_code: plain(zone_code),
    price: Number(price),
  })),
})

export function pick<T extends object>(source: T, fields: readonly (keyof T)[]): Partial<T> {
  return Object.fromEntries(fields.map((field) => [field, source[field]])) as Partial<T>
}

// 以下的上限與後端相同（docs/API.md「活動」）
export const MAX_ZONES = 100
const MAX_PRICE = 10_000_000
export const DUPLICATE_ZONE = '區域代碼不可重複'

/** 後端以字元計算，因此 emoji 為 1 個字元。 */
function textError(value: string, max: number, required?: string): string | undefined {
  const { length } = [...plain(value)]
  if (length === 0) return required
  return length > max ? `最多 ${max} 個字元` : undefined
}

/** 沒有錯誤時為 `null`。發布後的區域與時間不檢查：提前結束售票後，結束可能早於開始。 */
export function validate(
  values: EventValues,
  event: Pick<EventContent, 'status'> | null,
): FormErrors | null {
  const found: Partial<Record<FieldName, string | undefined>> = {
    title: textError(values.title, 200, '請輸入標題'),
    category: textError(values.category, 50, '請輸入分類'),
    venue: textError(values.venue, 200, '請輸入場地'),
    description: textError(values.description, 5000),
  }
  const rows: FormErrors['rows'] = {}
  if (!isLockedField(event, 'zones')) {
    const { sale_starts_at: start, sale_ends_at: end, zones } = values
    if (start === null) found.sale_starts_at = '請選擇開賣時間'
    if (end === null) found.sale_ends_at = '請選擇售票結束時間'
    else if (start !== null && Date.parse(end) <= Date.parse(start)) {
      found.sale_ends_at = '必須晚於開賣時間'
    }
    if (zones.length === 0) found.zones = '至少需要 1 個區域'
    if (zones.length > MAX_ZONES) found.zones = `最多 ${MAX_ZONES} 個區域`
    const codes = new Set<string>()
    for (const { key, zone_code, price } of zones) {
      const code = plain(zone_code)
      const row = {
        zone_code:
          textError(zone_code, 20, '請輸入區域代碼') ?? (codes.has(code) ? DUPLICATE_ZONE : undefined),
        price:
          typeof price === 'number' && Number.isInteger(price) && price >= 0 && price <= MAX_PRICE
            ? undefined
            : '請輸入 0～10,000,000 的整數',
      }
      codes.add(code)
      if (row.zone_code ?? row.price) rows[key] = row
    }
  }
  const errors: FormErrors = { ...found, rows }
  return hasErrors(errors) ? errors : null
}

export const hasErrors = (errors: FormErrors) =>
  FIELDS.some((field) => errors[field]) ||
  Object.values(errors.rows).some((row) => row.zone_code ?? row.price)

/**
 * 將後端的欄位錯誤對應到輸入框。`zones.0.price` 的索引為送出時的順序，因此 `rows` 必須是送出時的內容。
 * 沒有對應輸入框的錯誤放在 `others`，仍須顯示。
 */
export function placeErrors(fields: FieldError[], zones: ZoneRow[]) {
  const errors: FormErrors = { rows: {} }
  const others: string[] = []
  for (const { field, message } of fields) {
    const [, index, name] = /^zones\.(\d+)\.(zone_code|price)$/.exec(field) ?? []
    const row = index === undefined ? undefined : zones[Number(index)]
    if (row && (name === 'zone_code' || name === 'price')) {
      errors.rows[row.key] = { [name]: message, ...errors.rows[row.key] }
    } else if (FIELDS.includes(field as FieldName)) {
      errors[field as FieldName] ??= message
    } else {
      others.push(field === 'body' ? message : `${field}：${message}`)
    }
  }
  return { errors, others }
}
