import { ApiError, NETWORK_ERROR, TIMEOUT } from './errors'

const API_PREFIX = '/api/v1'

/** 付款會在同一個請求內等待金流服務，最多 5 秒，因此必須更長。 */
export const REQUEST_TIMEOUT_MS = 15_000

type QueryValue = string | number | boolean | readonly string[] | undefined

export interface RequestOptions {
  /** `FormData` 以 multipart 傳送，其餘為 JSON。 */
  body?: unknown
  query?: Record<string, QueryValue>
  headers?: Record<string, string>
  signal?: AbortSignal
  /** 包含傳送內容的時間，上傳檔案時必須放寬。 */
  timeoutMs?: number
}

type Method = 'GET' | 'POST' | 'PATCH' | 'DELETE'

export async function request<T>(method: Method, path: string, options?: RequestOptions): Promise<T> {
  return (await requestWithStatus<T>(method, path, options)).data
}

/** 成功的狀態碼帶有意義時使用，例如以 200 與 202 分辨既有與新的 job。 */
export async function requestWithStatus<T>(
  method: Method,
  path: string,
  { body, query, headers, signal, timeoutMs = REQUEST_TIMEOUT_MS }: RequestOptions = {},
): Promise<{ status: number; data: T }> {
  const timeout = AbortSignal.timeout(timeoutMs)
  // multipart 的 Content-Type 含有分隔字串，必須由瀏覽器產生
  const isJson = body !== undefined && !(body instanceof FormData)
  let response: Response
  let text: string
  try {
    response = await fetch(buildUrl(path, query), {
      method,
      headers: { ...(isJson && { 'Content-Type': 'application/json' }), ...headers },
      body: isJson ? JSON.stringify(body) : (body as FormData | undefined),
      signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
    })
    text = await response.text()
  } catch (cause) {
    // 呼叫者主動取消，不是錯誤
    if (signal?.aborted) throw cause
    throw new ApiError(timeout.aborted ? TIMEOUT : NETWORK_ERROR, { cause })
  }
  if (!response.ok) throw parseError(response, text)
  const { status } = response
  if (status === 204) return { status, data: undefined as T }
  try {
    return { status, data: JSON.parse(text) as T }
  } catch (cause) {
    throw new ApiError('internal_error', { requestId: requestIdOf(response), cause })
  }
}

/** 也用於以連結下載檔案。 */
export function buildUrl(path: string, query: Record<string, QueryValue> = {}): URL {
  const url = new URL(API_PREFIX + path, window.location.origin)
  for (const [name, value] of Object.entries(query)) {
    if (value === undefined) continue
    for (const item of Array.isArray(value) ? value : [value]) {
      url.searchParams.append(name, String(item))
    }
  }
  return url
}

function requestIdOf(response: Response): string | null {
  return response.headers.get('X-Request-ID')
}

/** 無法解析的回應視為系統錯誤，413 除外。 */
function parseError(response: Response, text: string): ApiError {
  let error: unknown
  try {
    error = (JSON.parse(text) as { error?: unknown } | null)?.error
  } catch {
    error = undefined
  }
  const { code, request_id, details } = (error ?? {}) as Record<string, unknown>
  if (typeof code !== 'string') {
    // 由 API 之前的代理拒絕時，內容可能是 HTML，但仍須說明是檔案過大
    const fallback = response.status === 413 ? 'file_too_large' : 'internal_error'
    return new ApiError(fallback, { requestId: requestIdOf(response) })
  }
  return new ApiError(code, {
    requestId: typeof request_id === 'string' ? request_id : requestIdOf(response),
    details: typeof details === 'object' && details !== null ? (details as Record<string, unknown>) : {},
  })
}
