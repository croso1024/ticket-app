import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { beforeEach, expect, test, vi } from 'vitest'

import { COLUMN_LABEL_HEIGHT, createGrid, measureMap } from '@/features/seats/map/geometry'
import { MOCK_USERS } from '@/mocks/auth'
import { api, errorResponse } from '@/mocks/http'
import type { TicketingMock } from '@/mocks/ticketing'
import { renderApp } from '@/test/renderApp'
import { server } from '@/test/server'
import { placeOrder, startTicketing, takeSeats } from '@/test/ticketing'

const WIDTH = 1000

beforeEach(() => {
  // jsdom 不計算版面
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(WIDTH)
})

// 載入圖示的動畫在 jsdom 不會結束，名稱前可能仍有 loading
const lockButton = (count: number) =>
  screen.findByRole('button', { name: new RegExp(`鎖定 ${count} 個座位$`) })
const panel = () => screen.findByRole('region', { name: '購票' })
const isLive = () => screen.findByText('即時更新中')

/** 對座位圖上某個座位的中心執行滑鼠事件。 */
async function onSeat(mock: TicketingMock, seatId: number, fire: typeof fireEvent.click) {
  const map = await screen.findByRole('img', { name: /區座位圖/ })
  const layout = mock.getLayout(MOCK_USERS.admin, 1)
  for (const zone of layout.zones) {
    const grid = createGrid(zone)
    const size = measureMap(grid, WIDTH)
    const cell = grid.rows.flat().find((item) => item.seatId === seatId)
    if (!cell) continue
    fire(map, {
      clientX: size.left + (cell.column + 0.5) * size.pitch,
      clientY: COLUMN_LABEL_HEIGHT + (cell.row + 0.5) * size.pitch,
    })
  }
}
const click = (mock: TicketingMock, seatId: number) => onSeat(mock, seatId, fireEvent.click)

test('跨區點選座位並下單', async () => {
  const { mock } = startTicketing()
  const { user, currentPath } = renderApp('/events/1')
  await isLive()
  await click(mock, 7)
  await user.click(screen.getByRole('button', { name: /B 區/ }))
  await click(mock, 12)
  expect(await panel()).toHaveTextContent('A 區 2 排 2 號NT$4,800')
  expect(await panel()).toHaveTextContent('B 區 1 排 2 號NT$3,010')
  await user.click(await lockButton(2))
  await waitFor(() => expect(currentPath()).toMatch(/^\/orders\//))
  const [order] = mock.listOrders(MOCK_USERS.user, 1, [])
  expect(order?.items.map((item) => item.seat_id)).toEqual([7, 12])
})

test('再次點選可取消，也可由清單移除', async () => {
  const { mock } = startTicketing()
  const { user } = renderApp('/events/1')
  await isLive()
  await click(mock, 1)
  await click(mock, 2)
  await click(mock, 1)
  expect(await lockButton(1)).toBeEnabled()
  await user.click(screen.getByRole('button', { name: '移除 A 區 1 排 2 號' }))
  expect(await screen.findByRole('button', { name: '請先選擇座位' })).toBeDisabled()
})

test('不可選取其他人與自己的座位，也不可超過剩餘額度', async () => {
  const { mock } = startTicketing()
  placeOrder(mock, 2) // 座位 1、2
  takeSeats(mock, [3])
  renderApp('/events/1')
  await isLive()
  await screen.findByText('已用 2，本次 0')
  for (const id of [1, 3, 4, 5, 6]) await click(mock, id)
  expect(await lockButton(2)).toBeEnabled()
  expect(await screen.findByText('每人最多 4 張，無法再選取座位')).toBeInTheDocument()
})

test('滑鼠移到座位上時顯示名稱、狀態與票價', async () => {
  const { mock } = startTicketing()
  placeOrder(mock, 1)
  takeSeats(mock, [10], 'sold')
  renderApp('/events/1')
  await isLive()
  await screen.findByText('已用 1，本次 0')
  await onSeat(mock, 10, fireEvent.mouseMove)
  expect(await screen.findByText('已售出，NT$4,800')).toBeInTheDocument()
  await onSeat(mock, 1, fireEvent.mouseMove)
  expect(await screen.findByText('你鎖定的，NT$4,800')).toBeInTheDocument()
})

test('已選取的座位被其他人鎖定時，取消選取並說明', async () => {
  const { mock } = startTicketing()
  const { user } = renderApp('/events/1')
  await isLive()
  await click(mock, 1)
  await click(mock, 2)
  await lockButton(2)
  takeSeats(mock, [2])
  expect(await screen.findByText('A 區 1 排 2 號已取消選取，請重新選擇。')).toBeInTheDocument()
  expect(await lockButton(1)).toBeEnabled()
  // 系統配位與選取的座位無關
  await user.click(screen.getByRole('button', { name: '系統配位' }))
  expect(screen.queryByText(/已取消選取/)).not.toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: '自己選位' }))
  expect(screen.getByText(/已取消選取/)).toBeInTheDocument()
  // 之後釋出也不會自動選回
  takeSeats(mock, [2], 'available')
  await screen.findByText('可購買 10，鎖定中 0')
  expect(await lockButton(1)).toBeEnabled()
})

test('下單期間收到自己的鎖定事件，不會誤認為被其他人搶走', async () => {
  const { mock } = startTicketing()
  let release: () => void = () => undefined
  const isReleased = new Promise<void>((done) => (release = done))
  server.use(
    http.post(api('/orders'), async ({ request }) => {
      const body = (await request.json()) as never
      const { order } = mock.createOrder(MOCK_USERS.user, body, request.headers.get('Idempotency-Key'))
      // 事件已送出，但回應較晚到達
      await isReleased
      return HttpResponse.json(order as never, { status: 201 })
    }),
  )
  const { user, currentPath } = renderApp('/events/1')
  await isLive()
  await click(mock, 1)
  await user.click(await lockButton(1))
  await screen.findByText('可購買 9，鎖定中 1')
  expect(screen.queryByText(/其他人鎖定/)).not.toBeInTheDocument()
  release()
  await waitFor(() => expect(currentPath()).toMatch(/^\/orders\//))
})

test('買到最後一個座位時，售完的畫面不會中斷下單', async () => {
  const { mock } = startTicketing()
  takeSeats(mock, [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13], 'sold')
  const { user, currentPath } = renderApp('/events/1')
  await isLive()
  await click(mock, 1)
  await user.click(await lockButton(1))
  await waitFor(() => expect(currentPath()).toMatch(/^\/orders\//))
})

test('座位在送出時已被鎖定，列出無法鎖定的座位', async () => {
  const { mock, stream } = startTicketing()
  const { user } = renderApp('/events/1')
  await isLive()
  await click(mock, 1)
  await click(mock, 2)
  // 事件尚未送達，畫面仍顯示為可購買
  stream.drop(() => takeSeats(mock, [2]))
  await user.click(await lockButton(2))
  expect(within(await panel()).getByRole('alert')).toHaveTextContent('A 區 1 排 2 號已無法選取')
  expect(await lockButton(1)).toBeEnabled()
  // 系統配位與選取的座位無關
  await user.click(screen.getByRole('button', { name: '系統配位' }))
  expect(within(await panel()).queryByRole('alert')).not.toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: '自己選位' }))
  expect(within(await panel()).getByRole('alert')).toHaveTextContent('A 區 1 排 2 號已無法選取')
  await click(mock, 3)
  expect(within(await panel()).queryByRole('alert')).not.toBeInTheDocument()
})

test('系統配位的座位不足時，切換到自己選位後不顯示；其他錯誤仍顯示', async () => {
  startTicketing()
  const { user } = renderApp('/events/1')
  await isLive()
  await user.click(screen.getByRole('button', { name: '系統配位' }))
  const fail = (status: number, code: string) =>
    server.use(http.post(api('/orders'), () => errorResponse(status, code), { once: true }))
  fail(409, 'seats_unavailable')
  await user.click(await lockButton(2))
  expect(within(await panel()).getByRole('alert')).toHaveTextContent('A 區的座位不足 2 個')
  await user.click(screen.getByRole('button', { name: '自己選位' }))
  expect(within(await panel()).queryByRole('alert')).not.toBeInTheDocument()

  await user.click(screen.getByRole('button', { name: '系統配位' }))
  fail(403, 'something_new')
  await user.click(await lockButton(2))
  await user.click(await screen.findByRole('button', { name: '自己選位' }))
  expect(within(await panel()).getByRole('alert')).toHaveTextContent('系統發生錯誤')
})

test('售完時說明仍有鎖定中的座位，釋出後自動恢復選位', async () => {
  const { mock } = startTicketing()
  takeSeats(mock, [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12], 'sold')
  takeSeats(mock, [13])
  renderApp('/events/1')
  expect(await screen.findByText('目前沒有可購買的座位')).toBeInTheDocument()
  expect(screen.getByText(/仍有 1 個座位鎖定中/)).toBeInTheDocument()
  expect(screen.getByText('暫無座位')).toBeInTheDocument()
  takeSeats(mock, [13], 'available')
  expect(await screen.findByRole('button', { name: '請先選擇座位' })).toBeInTheDocument()
})

test('斷線期間仍可下單，重新連線後更新座位', async () => {
  const { mock, stream } = startTicketing()
  const { user, currentPath } = renderApp('/events/1')
  await isLive()
  await click(mock, 1)
  stream.disconnect()
  expect(await screen.findByText(/連線中斷，正在重新連線/)).toBeInTheDocument()
  await user.click(await lockButton(1))
  await waitFor(() => expect(currentPath()).toMatch(/^\/orders\//))
})

test('重新連線後更新座位與自己的訂單', async () => {
  const { mock, stream } = startTicketing()
  renderApp('/events/1')
  await isLive()
  stream.disconnect()
  await screen.findByText(/連線中斷，正在重新連線/)
  // 中斷期間在另一個裝置下單
  placeOrder(mock, 2)
  expect(await screen.findByText('可購買 8，鎖定中 2')).toBeInTheDocument()
  expect(await screen.findByText('1 筆訂單等待付款')).toBeInTheDocument()
})

test('斷線時最後的狀態為售完，仍可嘗試下單', async () => {
  const { mock, stream } = startTicketing()
  takeSeats(mock, Array.from({ length: 13 }, (_, index) => index + 1), 'sold')
  renderApp('/events/1')
  expect(await screen.findByText('目前沒有可購買的座位')).toBeInTheDocument()
  stream.disconnect()
  expect(await screen.findByRole('button', { name: '系統配位' })).toBeEnabled()
})

test('前一次其實已經成功時引導付款，並恢復判斷已選取的座位', async () => {
  const { mock } = startTicketing()
  let isLost = true
  server.use(
    http.post(api('/orders'), async ({ request }) => {
      const body = (await request.json()) as never
      const { order } = mock.createOrder(MOCK_USERS.user, body, request.headers.get('Idempotency-Key'))
      return isLost ? HttpResponse.error() : HttpResponse.json(order as never, { status: 201 })
    }),
  )
  const { user } = renderApp('/events/1')
  await isLive()
  await click(mock, 1)
  await click(mock, 2)
  await user.click(await lockButton(2))
  expect(await screen.findByText('無法連線到系統', {}, { timeout: 6000 })).toBeInTheDocument()
  // 結果不明時不可說座位被其他人搶走
  expect(screen.queryByText(/其他人鎖定/)).not.toBeInTheDocument()
  isLost = false
  await click(mock, 2)
  await click(mock, 3)
  await user.click(await lockButton(2))
  expect(await screen.findByText('上一次的請求已經鎖定座位')).toBeInTheDocument()
  expect(mock.listOrders(MOCK_USERS.user, 1, [])).toHaveLength(1)
  // 1 號已屬於自己，只留下 3 號
  expect(await lockButton(1)).toBeEnabled()
  takeSeats(mock, [3])
  expect(await screen.findByRole('button', { name: /請先選擇座位$/ })).toBeInTheDocument()
})

test('漏了事件時自動重新取得', async () => {
  const { mock, stream } = startTicketing()
  renderApp('/events/1')
  await isLive()
  stream.drop(() => takeSeats(mock, [1]))
  takeSeats(mock, [2])
  expect(await screen.findByText('可購買 8，鎖定中 2')).toBeInTheDocument()
})

test('即時連線以 4401 關閉且憑證已失效時，導向登入頁', async () => {
  const { auth, stream } = startTicketing()
  const { currentPath } = renderApp('/events/1')
  await isLive()
  auth.current = null
  stream.disconnect(4401)
  await waitFor(() => expect(currentPath()).toBe('/login?returnTo=%2Fevents%2F1'))
  await waitFor(() => expect(stream.connectionCount).toBe(0))
})

test('無法取得座位圖時仍可使用系統配位', async () => {
  startTicketing()
  server.use(http.get(api('/events/:id/seats/layout'), () => errorResponse(404, 'not_found')))
  renderApp('/events/1')
  expect(await screen.findByText('無法取得座位圖')).toBeInTheDocument()
  expect(await lockButton(2)).toBeEnabled()
})

test('Viewer 可查看座位圖但不可選取', async () => {
  const { mock } = startTicketing('viewer')
  renderApp('/events/1')
  await isLive()
  await click(mock, 1)
  await onSeat(mock, 1, fireEvent.mouseMove)
  expect(await screen.findByText('可購買，NT$4,800')).toBeInTheDocument()
  expect(screen.getByRole('heading', { name: '僅供瀏覽' })).toBeInTheDocument()
})
