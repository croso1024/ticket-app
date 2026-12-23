import type { FieldError } from '@/api/errors'
import type { Zone } from '@/api/types'

const TEXT_LIMITS: Record<string, [min: number, max: number]> = {
  title: [1, 200],
  description: [0, 5000],
  category: [1, 50],
  venue: [1, 200],
}
const TIMES = ['sale_starts_at', 'sale_ends_at']
const KNOWN = [...Object.keys(TEXT_LIMITS), ...TIMES, 'zones']

/**
 * 依後端的 `CreateEventRequest` 與 `UpdateEventRequest` 檢查並移除前後的空白，文字與後端相同。
 *
 * 只檢查畫面可能送出的內容，不是完整的 schema。
 */
export function parseEventBody(
  body: Record<string, unknown>,
  isUpdate: boolean,
): { content: Record<string, unknown>; errors: FieldError[] } {
  const content: Record<string, unknown> = {}
  const errors: FieldError[] = []
  const reject = (field: string, message: string) => errors.push({ field, message })

  if (isUpdate && !Number.isInteger(body.version)) reject('version', '此欄位為必填')
  for (const [name, [min, max]] of Object.entries(TEXT_LIMITS)) {
    const value = body[name]
    if (value === undefined) {
      if (!isUpdate && min > 0) reject(name, '此欄位為必填')
      if (!isUpdate && min === 0) content[name] = ''
    } else content[name] = parseText(name, value, min, max, reject)
  }
  for (const name of TIMES) {
    const value = body[name]
    if (value === undefined) {
      if (!isUpdate) reject(name, '此欄位為必填')
    } else if (typeof value !== 'string' || !/^\d{4}-.+T.+(Z|[+-]\d\d:\d\d)$/.test(value)) {
      reject(name, '必須是包含時區的 ISO 8601 時間，例如 2026-12-24T04:00:00Z')
    } else if (Number(value.slice(0, 4)) < 2000 || Number(value.slice(0, 4)) > 2100) {
      reject(name, '年份超出範圍')
    } else content[name] = value
  }
  const { sale_starts_at: start, sale_ends_at: end } = content as Record<string, string | undefined>
  if (start && end && Date.parse(end) <= Date.parse(start)) reject('sale_ends_at', '必須晚於開賣時間')

  if (Array.isArray(body.zones)) content.zones = parseZones(body.zones as Zone[], reject)
  else if (!isUpdate) reject('zones', '此欄位為必填')
  for (const name of Object.keys(body)) {
    if (!KNOWN.includes(name) && !(isUpdate && name === 'version')) reject(name, '沒有這個欄位')
  }
  if (isUpdate && errors.length === 0 && Object.keys(content).length === 0) {
    reject('body', '至少需要一個要修改的欄位')
  }
  return { content, errors }
}

type Reject = (field: string, message: string) => void

function parseText(field: string, value: unknown, min: number, max: number, reject: Reject): string {
  const text = String(value).trim()
  const { length } = [...text]
  if (length < min) reject(field, `至少需要 ${min} 個字元`)
  if (length > max) reject(field, `最多 ${max} 個字元`)
  return text
}

function parseZones(zones: Zone[], reject: Reject): Zone[] {
  let isValid = true
  const rejectZone: Reject = (field, message) => {
    isValid = false
    reject(field, message)
  }
  const parsed = zones.map(({ zone_code, price }, index) => {
    if (!Number.isInteger(price)) rejectZone(`zones.${index}.price`, '必須是整數')
    else if (price < 0) rejectZone(`zones.${index}.price`, '不可小於 0')
    else if (price > 10_000_000) rejectZone(`zones.${index}.price`, '不可大於 10000000')
    return {
      zone_code: parseText(`zones.${index}.zone_code`, zone_code, 1, 20, rejectZone),
      price,
    }
  })
  if (zones.length === 0) reject('zones', '至少需要 1 項')
  else if (zones.length > 100) reject('zones', '最多 100 項')
  // 個別區域都正確時，才檢查整個清單
  else if (isValid && new Set(parsed.map((zone) => zone.zone_code)).size !== parsed.length) {
    reject('zones', '區域代碼不可重複')
  }
  return parsed
}
