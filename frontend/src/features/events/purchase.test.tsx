import { screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, test } from 'vitest'

import { MOCK_USERS } from '@/mocks/auth'
import { api, errorResponse } from '@/mocks/http'
import { regularZone } from '@/mocks/ticketing'
import { renderApp } from '@/test/renderApp'
import { server } from '@/test/server'
import { fromNow, placeOrder, startTicketing } from '@/test/ticketing'

const lockButton = (count: number) => screen.findByRole('button', { name: `鎖定 ${count} 個座位` })

/** 開啟活動頁並切換到系統配位。 */
async function openAuto(path = '/events/1') {
  const app = renderApp(path)
  await app.user.click(await screen.findByRole('button', { name: '系統配位' }))
  return app
}
const panel = () => screen.findByRole('region', { name: '購票' })

test('選擇區域與張數，下單後前往訂單頁', async () => {
  const { mock } = startTicketing()
  const { user, currentPath } = await openAuto()
  await user.click(await screen.findByRole('button', { name: /B 區/ }))
  await user.click(screen.getByRole('button', { name: '3' }))
  // 3 × 3010 = 9030，服務費 451.5 進位為 452
  expect(await panel()).toHaveTextContent('服務費 5%NT$452')
  expect(await panel()).toHaveTextContent('總計NT$9,482')
  await user.click(await lockButton(3))
  expect(await screen.findByText('座位已鎖定，等待付款')).toBeInTheDocument()
  const [order] = mock.listOrders(MOCK_USERS.user, 1, [])
  expect(currentPath()).toBe(`/orders/${order?.id}`)
  expect(order?.total).toBe(9482)
})

test('依自己的訂單計算剩餘額度，張數自動調低', async () => {
  const { mock } = startTicketing()
  placeOrder(mock, 3)
  await openAuto()
  expect(await lockButton(1)).toBeEnabled()
  expect(screen.getByText('已用 3，本次 1')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: '2' })).toBeDisabled()
})

test('額度用完時不可下單', async () => {
  const { mock } = startTicketing()
  placeOrder(mock, 4)
  await openAuto()
  expect(await screen.findByRole('button', { name: '已達購票上限' })).toBeDisabled()
})

test('無法取得自己的訂單時仍可下單，由後端判斷額度', async () => {
  startTicketing()
  server.use(http.get(api('/orders'), () => errorResponse(403, 'forbidden')))
  await openAuto()
  expect(await lockButton(2)).toBeEnabled()
  expect(screen.getByText('尚未取得已用張數，本次 2')).toBeInTheDocument()
})

test('多筆待付款的訂單顯示筆數，並前往訂單列表', async () => {
  const { mock } = startTicketing()
  const first = placeOrder(mock, 1)
  renderApp('/events/1')
  expect(await screen.findByRole('link', { name: '前往付款' })).toHaveAttribute('href', `/orders/${first.id}`)
  placeOrder(mock, 1)
  window.dispatchEvent(new Event('visibilitychange'))
  expect(await screen.findByText('2 筆訂單等待付款')).toBeInTheDocument()
  expect(screen.getByRole('link', { name: '前往付款' })).toHaveAttribute('href', '/orders')
})

test('售票結束後仍顯示待付款的訂單', async () => {
  const { mock } = startTicketing()
  placeOrder(mock)
  mock.endSale(1)
  renderApp('/events/1')
  expect(await screen.findByRole('heading', { name: '售票已結束' })).toBeInTheDocument()
  expect(await screen.findByText('1 筆訂單等待付款')).toBeInTheDocument()
})

test('開賣時間到達時自動開放，不需重新整理', async () => {
  const { mock } = startTicketing()
  mock.addEvent({ id: 2, sale_starts_at: fromNow(1) }, [regularZone('A', 100, 1, 4)])
  renderApp('/events/2')
  expect(await screen.findByRole('heading', { name: '距離開賣' })).toBeInTheDocument()
  let requests = 0
  server.events.on('request:start', ({ request }) => {
    if (request.url.endsWith('/events/2')) requests += 1
  })
  expect(await screen.findByRole('button', { name: '系統配位' }, { timeout: 3000 })).toBeEnabled()
  // 隨後在 2 秒內重新取得活動（U1）
  await waitFor(() => expect(requests).toBe(1), { timeout: 2500 })
  server.events.removeAllListeners()
})

test('電腦的時鐘不準時，以伺服器時間判斷是否開賣', async () => {
  const { mock } = startTicketing()
  // 伺服器的時間比這台電腦快 1 小時，活動在伺服器上已經開賣
  const event = mock.getEvent(MOCK_USERS.user, 1)
  server.use(
    http.get(api('/events/1'), () =>
      HttpResponse.json({ ...event, sale_starts_at: fromNow(1800), server_time: fromNow(3600) }),
    ),
  )
  await openAuto()
  expect(await lockButton(2)).toBeEnabled()
})

test('Viewer 只能瀏覽，且不查詢訂單', async () => {
  startTicketing('viewer')
  let orderRequests = 0
  server.events.on('request:start', ({ request }) => {
    if (new URL(request.url).pathname.endsWith('/orders')) orderRequests += 1
  })
  renderApp('/events/1')
  expect(await screen.findByRole('heading', { name: '僅供瀏覽' })).toBeInTheDocument()
  expect(orderRequests).toBe(0)
  server.events.removeAllListeners()
})

test.each<[string, number, string, Record<string, unknown>, string]>([
  ['座位不足', 409, 'seats_unavailable', {}, 'A 區的座位不足 2 個'],
  ['超過上限', 409, 'purchase_limit_exceeded', { limit: 4, remaining: 1 }, '你還可以購買 1 張。'],
  ['售票結束', 409, 'sale_not_open', { reason: 'ended' }, '這場活動已停止販售'],
  ['尚未開賣', 409, 'sale_not_open', { reason: 'not_started' }, '時間到會自動開放選位'],
  ['活動未發布', 409, 'sale_not_open', { reason: 'not_published' }, '活動尚未發布'],
  ['key 重複使用', 422, 'idempotency_key_reused', {}, '無法送出訂單'],
  ['沒有權限', 403, 'forbidden', {}, '沒有權限執行此操作'],
  ['未知的 code', 409, 'something_new', {}, '系統發生錯誤，請再試一次'],
])('下單失敗：%s', async (_, status, code, details, text) => {
  startTicketing()
  server.use(http.post(api('/orders'), () => errorResponse(status, code, details)))
  const { user, currentPath } = await openAuto()
  await user.click(await lockButton(2))
  expect(within(await panel()).getByRole('alert')).toHaveTextContent(text)
  expect(currentPath()).toBe('/events/1')
})

test('沒有收到回應時，以相同的 key 自動重送並得到同一筆訂單', async () => {
  const { mock } = startTicketing()
  const keys: (string | null)[] = []
  server.use(
    http.post(
      api('/orders'),
      async ({ request }) => {
        // 後端已建立訂單，但回應遺失
        const key = request.headers.get('Idempotency-Key')
        keys.push(key)
        mock.createOrder(MOCK_USERS.user, (await request.json()) as never, key)
        return HttpResponse.error()
      },
      { once: true },
    ),
  )
  server.events.on('request:start', ({ request }) => {
    if (request.method === 'POST') keys.push(request.headers.get('Idempotency-Key'))
  })
  const { user, currentPath } = await openAuto()
  await user.click(await lockButton(2))
  expect(await screen.findByText('正在確認下單結果')).toBeInTheDocument()
  await waitFor(() => expect(currentPath()).toMatch(/^\/orders\//), { timeout: 3000 })
  expect(new Set(keys).size).toBe(1)
  expect(mock.listOrders(MOCK_USERS.user, 1, [])).toHaveLength(1)
  server.events.removeAllListeners()
})

test.each(['/events/999', '/events/abc', '/orders/999', '/orders/0'])('%s 顯示找不到頁面', async (path) => {
  startTicketing()
  renderApp(path)
  expect(await screen.findByText('找不到這個頁面')).toBeInTheDocument()
  expect(screen.getByRole('link', { name: '回到活動列表' })).toBeInTheDocument()
})

test('下單時得知售票已提前結束，重新取得活動並更新畫面', async () => {
  const { mock } = startTicketing()
  const { user } = await openAuto()
  const button = await lockButton(2)
  mock.endSale(1)
  await user.click(button)
  expect(await screen.findByRole('heading', { name: '售票已結束' })).toBeInTheDocument()
  expect(screen.getByText('售票結束')).toBeInTheDocument()
})

test('超過上限時重新取得自己的訂單', async () => {
  const { mock } = startTicketing()
  const { user } = await openAuto()
  const button = await lockButton(2)
  // 在另一個裝置下單
  placeOrder(mock, 3)
  await user.click(button)
  expect(await screen.findByText(/你還可以購買 1 張/)).toBeInTheDocument()
  expect(await screen.findByText('已用 3，本次 1')).toBeInTheDocument()
})

test('送出前就有內容相同的訂單時，不會誤認為前一次已經成功', async () => {
  const { mock } = startTicketing()
  placeOrder(mock, 1)
  let isOffline = true
  server.use(http.post(api('/orders'), () => (isOffline ? HttpResponse.error() : undefined)))
  const { user, currentPath } = await openAuto()
  await screen.findByText('已用 1，本次 2')
  await user.click(screen.getByRole('button', { name: '1' }))
  await user.click(await lockButton(1))
  expect(await screen.findByText('無法連線到系統', {}, { timeout: 6000 })).toBeInTheDocument()
  isOffline = false
  await user.click(screen.getByRole('button', { name: /B 區/ }))
  await user.click(screen.getByRole('button', { name: /鎖定 1 個座位$/ }))
  await waitFor(() => expect(currentPath()).toMatch(/^\/orders\//))
}, 12_000)
