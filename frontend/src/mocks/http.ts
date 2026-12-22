import { HttpResponse } from 'msw'

/** 與後端相同的錯誤格式。 */
export function errorResponse(
  status: number,
  code: string,
  details: Record<string, unknown> = {},
): HttpResponse<any> { // eslint-disable-line @typescript-eslint/no-explicit-any
  const request_id = crypto.randomUUID().replaceAll('-', '')
  return HttpResponse.json(
    { error: { code, message: `mock: ${code}`, request_id, details } },
    { status, headers: { 'X-Request-ID': request_id } },
  )
}

export const api = (path: string) => `*/api/v1${path}`
