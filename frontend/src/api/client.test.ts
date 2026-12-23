import { http, HttpResponse } from 'msw'
import { expect, test, vi } from 'vitest'

import { api, errorResponse } from '@/mocks/http'
import { server } from '@/test/server'

import { request } from './client'
import { ApiError, fieldErrors, isSystemError, NETWORK_ERROR, TIMEOUT } from './errors'

async function failure(promise: Promise<unknown>): Promise<ApiError> {
  const error = await promise.then(
    () => undefined,
    (reason: unknown) => reason,
  )
  expect(error).toBeInstanceOf(ApiError)
  return error as ApiError
}

test('錯誤保留 code、details 與 request_id', async () => {
  server.use(
    http.get(api('/x'), () =>
      errorResponse(409, 'purchase_limit_exceeded', { limit: 4, remaining: 1 }),
    ),
  )
  const error = await failure(request('GET', '/x'))
  expect(error.code).toBe('purchase_limit_exceeded')
  expect(error.details).toEqual({ limit: 4, remaining: 1 })
  expect(error.requestId).toMatch(/^[0-9a-f]{32}$/)
  expect(isSystemError(error)).toBe(false)
})

test.each([
  ['不是 JSON 的錯誤', new Response('<html>', { status: 502, headers: { 'X-Request-ID': 'r1' } })],
  ['格式不同的錯誤', Response.json({ detail: 'x' }, { status: 500, headers: { 'X-Request-ID': 'r1' } })],
  ['狀態碼為 200 但不是 JSON', new Response('<html>', { headers: { 'X-Request-ID': 'r1' } })],
])('%s 視為系統錯誤', async (_, response) => {
  server.use(http.get(api('/x'), () => response))
  const error = await failure(request('GET', '/x'))
  expect([error.code, error.requestId]).toEqual(['internal_error', 'r1'])
  expect(isSystemError(error)).toBe(true)
})

test('無法連線時為系統錯誤', async () => {
  server.use(http.get(api('/x'), () => HttpResponse.error()))
  const error = await failure(request('GET', '/x'))
  expect(error.code).toBe(NETWORK_ERROR)
  expect(isSystemError(error)).toBe(true)
})

test('超過 15 秒沒有回應時視為逾時', async () => {
  const timeout = vi.spyOn(AbortSignal, 'timeout').mockReturnValue(AbortSignal.timeout(20))
  server.use(http.get(api('/x'), () => new Promise<never>(() => undefined)))
  const error = await failure(request('GET', '/x'))
  expect(timeout).toHaveBeenCalledWith(15_000)
  expect(error.code).toBe(TIMEOUT)
  expect(isSystemError(error)).toBe(true)
})

test('呼叫者主動取消時不轉換為 ApiError', async () => {
  server.use(http.get(api('/x'), () => HttpResponse.json({})))
  const controller = new AbortController()
  controller.abort()
  await expect(request('GET', '/x', { signal: controller.signal })).rejects.not.toBeInstanceOf(
    ApiError,
  )
})

test('同一個參數可重複指定，未提供的參數不送出', async () => {
  let search = ''
  server.use(
    http.get(api('/x'), ({ request }) => {
      search = new URL(request.url).search
      return HttpResponse.json({})
    }),
  )
  await request('GET', '/x', { query: { status: ['paid', 'expired'], event_id: 12, cursor: undefined } })
  expect(search).toBe('?status=paid&status=expired&event_id=12')
})

test('204 沒有內容', async () => {
  server.use(http.delete(api('/x'), () => new HttpResponse(null, { status: 204 })))
  await expect(request('DELETE', '/x')).resolves.toBeUndefined()
})

test('FormData 以 multipart 傳送，且可放寬時間上限', async () => {
  const timeout = vi.spyOn(AbortSignal, 'timeout')
  let contentType: string | null = null
  server.use(
    http.post(api('/x'), ({ request }) => {
      contentType = request.headers.get('Content-Type')
      return HttpResponse.json({})
    }),
  )
  const body = new FormData()
  body.set('mode', 'skip_invalid')
  await request('POST', '/x', { body, timeoutMs: 60_000 })
  // 沒有 boundary 時後端無法解析
  expect(contentType).toMatch(/^multipart\/form-data; ?boundary=.+/)
  expect(timeout).toHaveBeenCalledWith(60_000)
})

test('欄位錯誤只取出格式正確的項目', () => {
  const fields = [{ field: 'email', message: '格式錯誤' }, { field: 1 }, null]
  expect(fieldErrors(new ApiError('validation_failed', { details: { fields } }))).toEqual([
    { field: 'email', message: '格式錯誤' },
  ])
  expect(fieldErrors(new ApiError('forbidden', { details: { fields } }))).toEqual([])
})
