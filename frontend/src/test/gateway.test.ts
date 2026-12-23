/** 對 compose.test.yaml 啟動的 Gateway 測試前端檔案。在本機直接執行時沒有此服務，因此略過。 */
import { http, passthrough } from 'msw'
import { beforeEach, describe, expect, test } from 'vitest'

import { server } from './server'

const GATEWAY_URL = process.env.STACK_GATEWAY_URL ?? ''

const get = (path: string) => fetch(GATEWAY_URL + path)

describe.skipIf(!GATEWAY_URL)('Gateway', () => {
  // 這裡需要真正的網路
  beforeEach(() => server.use(http.all('*', () => passthrough())))

  test.each(['/', '/login', '/events', '/events/3?zone=A', '/orders/7', '/admin/monitor', '/admin/logs?request_id=1'])(
    '%s 回傳不快取的 index.html',
    async (path) => {
      const response = await get(path)
      expect(response.status).toBe(200)
      expect(response.headers.get('Content-Type')).toContain('text/html')
      expect(response.headers.get('Cache-Control')).toBe('no-store')
      expect(response.headers.get('X-Request-ID')).toMatch(/^[0-9a-f]{32}$/)
      expect(await response.text()).toContain('<div id="root">')
    },
  )

  test('程式檔可執行並長期快取', async () => {
    const html = await (await get('/')).text()
    const [script] = /\/assets\/[^"]+\.js/.exec(html) ?? []
    const response = await get(script ?? '')
    expect(response.status).toBe(200)
    // 類型錯誤時瀏覽器會拒絕執行
    expect(response.headers.get('Content-Type')).toContain('javascript')
    expect(response.headers.get('Cache-Control')).toContain('immutable')
  })

  test('不支援部分下載，因此不會產生預設的錯誤頁面', async () => {
    const html = await (await get('/')).text()
    const [script] = /\/assets\/[^"]+\.js/.exec(html) ?? []
    const response = await fetch(GATEWAY_URL + script, { headers: { Range: 'bytes=999999999-' } })
    expect(response.status).toBe(200)
  })

  test.each([
    '/eventsx',
    '/index.html',
    '/assets/',
    '/assets/missing.js',
    '/mockServiceWorker.js',
    '/api/v1',
    '/api/v1/events-missing',
  ])('%s 為 JSON 格式的 404，且不快取', async (path) => {
    const response = await get(path)
    expect(response.status).toBe(404)
    expect(response.headers.get('Cache-Control')).toBe('no-store')
    expect(await response.json()).toMatchObject({ error: { code: 'not_found' } })
  })
})
