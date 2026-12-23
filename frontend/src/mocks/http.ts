import { HttpResponse, type JsonBodyType } from 'msw'

import type { User } from '@/api/types'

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

export type CurrentUser = () => User | null | Promise<User | null>

/** 只開放 Admin 的端點。`read` 可直接回傳錯誤。 */
export async function respondToAdmin(
  currentUser: CurrentUser,
  read: (operator: User) => object | HttpResponse<JsonBodyType>,
) {
  const user = await currentUser()
  if (user === null) return errorResponse(401, 'unauthenticated')
  if (user.role !== 'admin') return errorResponse(403, 'forbidden')
  const result = read(user)
  return result instanceof HttpResponse ? result : HttpResponse.json(result as JsonBodyType)
}

/** 真正的 cursor 內容不公開；此處只以位置表示，不模擬翻頁期間新增資料的情況。 */
export function pageOf<T>(items: T[], query: URLSearchParams, defaultLimit = 20) {
  const start = Number(query.get('cursor') ?? 0)
  const end = start + Number(query.get('limit') ?? defaultLimit)
  return { items: items.slice(start, end), next_cursor: end < items.length ? String(end) : null }
}
