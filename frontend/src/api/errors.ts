/** 沒有收到後端的回應，由前端產生的 code。 */
export const NETWORK_ERROR = 'network_error'
export const TIMEOUT = 'timeout'

/** 所有失敗的請求。畫面只依 `code` 判斷，不使用 `message` 或狀態碼（DESIGN.md「錯誤格式」）。 */
export class ApiError extends Error {
  readonly code: string
  readonly requestId: string | null
  readonly details: Readonly<Record<string, unknown>>

  constructor(
    code: string,
    options: { requestId?: string | null; details?: Record<string, unknown>; cause?: unknown } = {},
  ) {
    super(code, { cause: options.cause })
    this.name = 'ApiError'
    this.code = code
    this.requestId = options.requestId ?? null
    this.details = options.details ?? {}
  }
}

const SYSTEM_ERRORS = new Set([NETWORK_ERROR, TIMEOUT, 'internal_error', 'service_unavailable'])

/** 系統錯誤或沒有收到回應。此時無法得知後端是否已處理。 */
export function isSystemError(error: unknown): boolean {
  return !(error instanceof ApiError) || SYSTEM_ERRORS.has(error.code)
}

export function hasCode(error: unknown, ...codes: string[]): error is ApiError {
  return error instanceof ApiError && codes.includes(error.code)
}

export interface FieldError {
  field: string
  message: string
}

/** `validation_failed` 各欄位的原因。 */
export function fieldErrors(error: unknown): FieldError[] {
  if (!hasCode(error, 'validation_failed') || !Array.isArray(error.details.fields)) return []
  return error.details.fields.filter(
    (item): item is FieldError =>
      typeof item === 'object' &&
      item !== null &&
      typeof (item as FieldError).field === 'string' &&
      typeof (item as FieldError).message === 'string',
  )
}
