import { ApiError, NETWORK_ERROR, TIMEOUT } from './errors'

const API_PREFIX = '/api/v1'

/** 付款會在同一個請求內等待金流服務，最多 5 秒，因此必須更長。 */
export const REQUEST_TIMEOUT_MS = 15_000

type QueryValue = string | number | boolean | readonly string[] | undefined

export interface RequestOptions {
  body?: unknown
  query?: Record<string, QueryValue>
  headers?: Record<string, string>
  signal?: AbortSignal
}

export async function request<T>(
  method: 'GET' | 'POST' | 'PATCH',
  path: string,
  { body, query, headers, signal }: RequestOptions = {},
): Promise<T> {
  const timeout = AbortSignal.timeout(REQUEST_TIMEOUT_MS)
  let response: Response
  let text: string
  try {
    response = await fetch(buildUrl(path, query), {
      method,
      headers: { ...(body === undefined ? {} : { 'Content-Type': 'application/json' }), ...headers },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
    })
    text = await response.text()
  } catch (cause) {
    // 呼叫者主動取消，不是錯誤
    if (signal?.aborted) throw cause
    throw new ApiError(timeout.aborted ? TIMEOUT : NETWORK_ERROR, { cause })
  }
  if (!response.ok) throw parseError(response, text)
  if (response.status === 204) return undefined as T
  try {
    return JSON.parse(text) as T
  } catch (cause) {
    throw new ApiError('internal_error', { requestId: requestIdOf(response), cause })
  }
}

function buildUrl(path: string, query: Record<string, QueryValue> = {}): URL {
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

/** 無法解析的回應一律視為系統錯誤。 */
function parseError(response: Response, text: string): ApiError {
  let error: unknown
  try {
    error = (JSON.parse(text) as { error?: unknown } | null)?.error
  } catch {
    error = undefined
  }
  const { code, request_id, details } = (error ?? {}) as Record<string, unknown>
  if (typeof code !== 'string') {
    return new ApiError('internal_error', { requestId: requestIdOf(response) })
  }
  return new ApiError(code, {
    requestId: typeof request_id === 'string' ? request_id : requestIdOf(response),
    details: typeof details === 'object' && details !== null ? (details as Record<string, unknown>) : {},
  })
}
