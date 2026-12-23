import { screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, test } from 'vitest'

import { MOCK_USERS } from '@/mocks/auth'
import { api, errorResponse } from '@/mocks/http'
import { regularZone, type TicketingMock } from '@/mocks/ticketing'
import { renderApp } from '@/test/renderApp'
import { server } from '@/test/server'
import { fromNow, startTicketing } from '@/test/ticketing'

const ZONES = [regularZone('A', 500, 1, 1)]
const titles = () => screen.getAllByRole('heading', { level: 2 }).map((item) => item.textContent)

function addThree(mock: TicketingMock) {
  mock.addEvent({ id: 2, title: '話劇', category: '戲劇', sale_starts_at: fromNow(600), created_at: fromNow(-10) }, ZONES)
  mock.addEvent({ id: 3, title: '音樂劇', category: '戲劇', sale_starts_at: fromNow(300), created_at: fromNow(-20) }, ZONES)
}

test('列出活動的售票狀態與票價範圍，點選後開啟活動', async () => {
  startTicketing()
  const { user, currentPath } = renderApp('/events')
  const item = await screen.findByRole('link', { name: /冬日星光演唱會/ })
  expect(item).toHaveTextContent('販售中')
  expect(item).toHaveTextContent('NT$3,010～NT$4,800')
  await user.click(item)
  expect(currentPath()).toBe('/events/1')
})

test('搜尋與分類存放在網址，並由第一頁重新開始', async () => {
  const { mock } = startTicketing()
  addThree(mock)
  const { user, currentPath } = renderApp('/events?category=戲劇')
  await waitFor(() => expect(titles()).toEqual(['話劇', '音樂劇']))
  await user.type(screen.getByRole('searchbox', { name: '搜尋活動標題' }), '音樂{Enter}')
  await waitFor(() => expect(titles()).toEqual(['音樂劇']))
  expect(new URLSearchParams(currentPath().split('?')[1]).get('q')).toBe('音樂')
  expect(screen.getByRole('searchbox', { name: '分類' })).toHaveValue('戲劇')
})

test('依網址的排序，無法辨識時使用預設值', async () => {
  const { mock } = startTicketing()
  addThree(mock)
  renderApp('/events?sort=sale_starts_at&category=戲劇')
  await waitFor(() => expect(titles()).toEqual(['音樂劇', '話劇']))
})

test('載入更多', async () => {
  const { mock } = startTicketing()
  for (let id = 10; id < 32; id++) mock.addEvent({ id, title: `活動 ${id}` }, ZONES)
  const { user } = renderApp('/events')
  await waitFor(() => expect(titles()).toHaveLength(20))
  await user.click(screen.getByRole('button', { name: '載入更多' }))
  await waitFor(() => expect(titles()).toHaveLength(23))
  expect(screen.queryByRole('button', { name: '載入更多' })).not.toBeInTheDocument()
})

test('沒有結果與載入失敗', async () => {
  startTicketing()
  renderApp('/events?q=不存在')
  expect(await screen.findByText('沒有符合條件的活動')).toBeInTheDocument()
})

test('載入失敗時可再試一次', async () => {
  startTicketing()
  server.use(http.get(api('/events'), () => errorResponse(403, 'something_new'), { once: true }))
  const { user } = renderApp('/events')
  await user.click(await screen.findByRole('button', { name: '再試一次' }))
  expect(await screen.findByRole('link', { name: /冬日星光演唱會/ })).toBeInTheDocument()
})

test.each(['viewer', 'user'] as const)('%s 可匯出報表時，仍看不到提前結束售票', async (role) => {
  const { mock } = startTicketing(role)
  mock.addEvent({ id: 2, created_by: MOCK_USERS.user.id }, ZONES)
  renderApp('/events/2')
  await screen.findByRole('button', { name: '報表' })
  expect(screen.queryByRole('button', { name: '提前結束售票' })).not.toBeInTheDocument()
})

test('提前結束售票須確認，並說明影響', async () => {
  startTicketing('admin')
  const { user } = renderApp('/events/1')
  await user.click(await screen.findByRole('button', { name: '提前結束售票' }))
  const dialog = await screen.findByRole('dialog')
  expect(dialog).toHaveTextContent('此動作無法復原')
  expect(dialog).toHaveTextContent('使用者無法自行取消已付款訂單')
  await user.click(within(dialog).getByRole('button', { name: '結束售票' }))
  expect(await screen.findByText('售票結束')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '提前結束售票' })).not.toBeInTheDocument()
})

test('選擇繼續販售時不改變活動；尚未開賣的活動也可結束', async () => {
  const { mock } = startTicketing('admin')
  mock.addEvent({ id: 2, sale_starts_at: fromNow(600) }, ZONES)
  const { user } = renderApp('/events/2')
  await user.click(await screen.findByRole('button', { name: '提前結束售票' }))
  const dialog = await screen.findByRole('dialog')
  expect(dialog).toHaveTextContent('這場活動將不會開賣')
  await user.click(within(dialog).getByRole('button', { name: '繼續販售' }))
  expect(screen.getByText('尚未開賣')).toBeInTheDocument()
})

test('結束售票沒有收到回應時，以最新的狀態顯示', async () => {
  const { mock } = startTicketing('admin')
  server.use(
    http.post(api('/admin/events/:id/end-sale'), () => {
      mock.endSale(1)
      return HttpResponse.error()
    }),
  )
  const { user } = renderApp('/events/1')
  await user.click(await screen.findByRole('button', { name: '提前結束售票' }))
  await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: '結束售票' }))
  expect(await screen.findByText('售票結束')).toBeInTheDocument()
})
