import { act, screen, waitFor, within } from '@testing-library/react'
import { delay, http, HttpResponse } from 'msw'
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
  expect(screen.getByRole('searchbox', { name: '搜尋活動標題' })).toHaveFocus()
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

// ---- 我的活動與管理的入口 ----

/** 活動 1 由 Admin 建立且已發布；2 為 User 的草稿；3 為 User 已發布的活動；4 為 Admin 的草稿。 */
function addManaged(mock: TicketingMock) {
  const own = { created_by: MOCK_USERS.user.id }
  mock.addEvent({ ...own, id: 2, title: '我的草稿', status: 'draft', created_at: fromNow(-10) }, ZONES)
  mock.addEvent({ ...own, id: 3, title: '我的已發布', created_at: fromNow(-20) }, ZONES)
  mock.addEvent({ id: 4, title: 'Admin 的草稿', status: 'draft', created_at: fromNow(-30) }, ZONES)
}
const choose = async (user: ReturnType<typeof renderApp>['user'], name: string, option: string) => {
  await user.click(screen.getByRole('combobox', { name }))
  await user.click(await screen.findByText(option, { selector: '.ant-select-item-option-content' }))
}

test('切換我的活動與狀態，條件存放在網址', async () => {
  const { mock } = startTicketing()
  addManaged(mock)
  const { user, currentPath } = renderApp('/events')
  await waitFor(() => expect(titles()).toEqual(['我的草稿', '我的已發布', '冬日星光演唱會']))
  await user.click(screen.getByText('我的活動'))
  await waitFor(() => expect(titles()).toEqual(['我的草稿', '我的已發布']))
  expect(currentPath()).toBe('/events?mine=true')
  await choose(user, '狀態', '已發布')
  await waitFor(() => expect(titles()).toEqual(['我的已發布']))
  expect(currentPath()).toBe('/events?mine=true&status=published')
  // 狀態在兩個檢視都有效
  await user.click(screen.getByText('所有活動'))
  await waitFor(() => expect(titles()).toEqual(['我的已發布', '冬日星光演唱會']))
  expect(currentPath()).toBe('/events?status=published')
})

test('改變篩選期間沿用前一次的列表時，售票狀態不變', async () => {
  startTicketing()
  const { user } = renderApp('/events')
  expect(await screen.findByRole('link', { name: /冬日星光演唱會/ })).toHaveTextContent('販售中')
  let release: () => void = () => undefined
  const isReleased = new Promise<void>((done) => (release = done))
  server.use(
    http.get(api('/events'), async () => {
      await isReleased
      return HttpResponse.json({ items: [], next_cursor: null, server_time: fromNow(0) })
    }),
  )
  await user.click(screen.getByText('我的活動'))
  // 等待超過一次時鐘的更新
  await delay(400)
  expect(screen.getByRole('link', { name: /冬日星光演唱會/ })).toHaveTextContent('販售中')
  release()
  expect(await screen.findByText('沒有符合條件的活動')).toBeInTheDocument()
})

test('列表在背景更新失敗時，保留列表並顯示原因', async () => {
  startTicketing()
  const { queryClient } = renderApp('/events')
  await screen.findByRole('link', { name: /冬日星光演唱會/ })
  server.use(http.get(api('/events'), () => errorResponse(403, 'something_new')))
  await act(() => queryClient.refetchQueries({ queryKey: ['events', 'list'] }))
  expect(await screen.findByText('系統發生錯誤，請再試一次')).toBeInTheDocument()
  expect(screen.getByRole('link', { name: /冬日星光演唱會/ })).toBeInTheDocument()
})

test('由網址還原篩選，無法辨識的狀態視為沒有篩選', async () => {
  const { mock } = startTicketing()
  addManaged(mock)
  const { router } = renderApp('/events?mine=true&status=draft')
  await waitFor(() => expect(titles()).toEqual(['我的草稿']))
  expect(screen.getByRole('radio', { name: '我的活動' })).toBeChecked()
  await act(() => router.navigate('/events?status=deleted'))
  await waitFor(() => expect(titles()).toHaveLength(3))
})

test('標示自己建立的活動；自己的草稿直接進入管理頁，其餘為活動頁', async () => {
  const { mock } = startTicketing()
  addManaged(mock)
  renderApp('/events')
  const link = (name: RegExp) => screen.getByRole('link', { name })
  expect(await screen.findByRole('link', { name: /我的草稿/ })).toHaveAttribute('href', '/events/2/manage')
  expect(link(/我的草稿/)).toHaveTextContent('我建立的')
  expect(link(/我的已發布/)).toHaveAttribute('href', '/events/3')
  expect(link(/我的已發布/)).toHaveTextContent('我建立的')
  expect(link(/冬日星光演唱會/)).not.toHaveTextContent('我建立的')
})

test('Admin 可由列表管理他人的草稿', async () => {
  const { mock } = startTicketing('admin')
  addManaged(mock)
  renderApp('/events')
  const item = await screen.findByRole('link', { name: /我的草稿/ })
  expect(item).toHaveAttribute('href', '/events/2/manage')
  expect(item).not.toHaveTextContent('我建立的')
})

test('Viewer 沒有我的活動與建立活動，網址的 mine 不生效', async () => {
  startTicketing('viewer')
  renderApp('/events?mine=true')
  expect(await screen.findByRole('link', { name: /冬日星光演唱會/ })).toBeInTheDocument()
  expect(screen.queryByText('我的活動')).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '建立活動' })).not.toBeInTheDocument()
})

test.each([
  ['admin', 3, true],
  ['user', 3, true],
  ['user', 1, false],
  ['viewer', 3, false],
] as const)('%s 在活動 %i 的管理入口：%s', async (role, id, isVisible) => {
  const { mock } = startTicketing(role)
  addManaged(mock)
  const { user, currentPath } = renderApp(`/events/${id}`)
  await screen.findByText('販售中')
  const button = screen.queryByRole('button', { name: '管理活動' })
  expect(button !== null).toBe(isVisible)
  if (button) {
    await user.click(button)
    expect(currentPath()).toBe(`/events/${id}/manage`)
  }
})
