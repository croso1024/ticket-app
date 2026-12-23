import { act, cleanup, screen, waitFor, within } from '@testing-library/react'
import { delay, http, HttpResponse } from 'msw'
import { afterEach, expect, test, vi } from 'vitest'

import type { ExportJob } from '@/api/types'
import { MOCK_USERS } from '@/mocks/auth'
import { api, errorResponse } from '@/mocks/http'
import type { MockExport } from '@/mocks/reports'
import { regularZone } from '@/mocks/ticketing'
import { renderApp } from '@/test/renderApp'
import { startReports } from '@/test/reports'
import { server } from '@/test/server'
import { fromNow } from '@/test/ticketing'

const PAGE = '/events/1/reports'
const VIEWER = MOCK_USERS.viewer.id
const local = (...time: [number, number, number, number]) =>
  new Date(2020, time[0] - 1, ...(time.slice(1) as [number, number, number])).toISOString()
/** 尚未過期的已完成匯出。 */
const READY: Partial<MockExport> = {
  status: 'succeeded',
  total_rows: 486_210,
  processed_rows: 486_210,
  finished_at: local(12, 24, 9, 31),
  expires_at: fromNow(3600),
}
const EXPIRED: Partial<MockExport> = { ...READY, expires_at: local(12, 25, 9, 31) }

afterEach(() => server.events.removeAllListeners())

// 以 role 尋找在筆數多時很慢
const rows = () => [...document.querySelectorAll<HTMLElement>('tr.ant-table-row')]
const findRow = async (timezone: string) => {
  const row = (await screen.findByText(timezone, { selector: 'td' })).closest('tr')
  if (row === null) throw new Error('找不到該列')
  return row
}
const buttonOf = async (action: '下載' | '刪除', timezone = 'Asia/Taipei') =>
  within(await findRow(timezone)).findByRole('button', { name: new RegExp(`^${action}`) })

/** 記錄與匯出有關的請求，例如 `GET /1`。 */
function recordRequests() {
  const sent: string[] = []
  server.events.on('request:start', ({ request }) => {
    const [, path] = new URL(request.url).pathname.split('/exports')
    if (path !== undefined) sent.push(`${request.method} ${path}`)
  })
  return sent
}

/** jsdom 不支援下載，因此記錄被點選的連結。 */
function recordDownloads() {
  const links: { path: string; hasDownload: boolean; target: string }[] = []
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    links.push({
      path: new URL(this.href).pathname,
      hasDownload: this.hasAttribute('download'),
      target: this.target,
    })
  })
  return links
}

async function selectTimezone(user: ReturnType<typeof renderApp>['user'], search: string, name: string) {
  const select = await screen.findByRole('combobox', { name: '報表使用的時區' })
  await user.click(select)
  await user.type(select, search)
  await user.click(await screen.findByText(name, { selector: '.ant-select-item-option-content' }))
}

// ---- 入口與權限 ----

test.each(['admin', 'viewer'] as const)('%s 由活動頁進入報表', async (role) => {
  startReports(role)
  const { user, currentPath } = renderApp('/events/1')
  await user.click(await screen.findByRole('button', { name: '報表' }))
  expect(currentPath()).toBe(PAGE)
  expect(await screen.findByText('冬日星光演唱會，活動編號 1')).toBeInTheDocument()
  await user.click(screen.getByRole('link', { name: '返回活動頁' }))
  expect(currentPath()).toBe('/events/1')
})

test('報表與管理頁可互相前往，Viewer 沒有管理的入口', async () => {
  startReports('admin')
  const { user, currentPath } = renderApp(PAGE)
  await user.click(await screen.findByRole('button', { name: '管理活動' }))
  expect(currentPath()).toBe('/events/1/manage')
  await user.click(await screen.findByRole('button', { name: '報表' }))
  expect(currentPath()).toBe(PAGE)
  cleanup()

  startReports('viewer')
  renderApp(PAGE)
  await screen.findByRole('button', { name: '開始匯出' })
  expect(screen.queryByRole('button', { name: '管理活動' })).not.toBeInTheDocument()
})

test('活動建立者可匯出自己的草稿', async () => {
  const { ticketing } = startReports('user')
  ticketing.addEvent({ id: 2, title: '草稿', status: 'draft', created_by: MOCK_USERS.user.id }, [
    regularZone('A', 500, 1, 1),
  ])
  const { user } = renderApp('/events/2')
  await user.click(await screen.findByRole('button', { name: '報表' }))
  await user.click(await screen.findByRole('button', { name: '開始匯出' }))
  expect(await findRow('Asia/Taipei')).toHaveTextContent('等待中')
  expect(screen.getByText(/只列出你建立的匯出/)).toBeInTheDocument()
})

test('其他使用者沒有入口，直接開啟網址時也不送出匯出的請求', async () => {
  startReports('user')
  const sent = recordRequests()
  renderApp('/events/1')
  await screen.findByRole('heading', { name: '冬日星光演唱會' })
  expect(screen.queryByRole('button', { name: '報表' })).not.toBeInTheDocument()
  renderApp(PAGE)
  expect(await screen.findByText('沒有權限執行此操作')).toBeInTheDocument()
  expect(sent).toEqual([])
})

test.each(['/events/abc/reports', '/events/2/reports'])('%s 為看不到的活動', async (path) => {
  const { ticketing } = startReports('viewer')
  ticketing.addEvent({ id: 2, status: 'draft' }, [])
  renderApp(path)
  expect(await screen.findByText('找不到這個頁面')).toBeInTheDocument()
})

test.each([
  ['forbidden', 403, '沒有權限執行此操作'],
  ['not_found', 404, '找不到這個頁面'],
])('頁面開啟後，更新時得到 %s，改為整頁的說明並停止查詢', async (code, status, title) => {
  const { mock } = startReports('viewer')
  mock.addJob({ created_by: VIEWER })
  renderApp(PAGE)
  await findRow('Asia/Taipei')
  server.use(http.get(api('/events/1/exports'), () => errorResponse(status, code)))
  expect(await screen.findByText(title)).toBeInTheDocument()
  expect(screen.queryByRole('table')).not.toBeInTheDocument()
  const sent = recordRequests()
  await new Promise((resolve) => setTimeout(resolve, 1300))
  expect(sent).toEqual([])
})

test('Admin 看到所有人的匯出，其他人只看到自己的', async () => {
  const { auth, mock } = startReports('admin')
  mock.addJob({ ...READY, timezone: 'UTC', created_by: VIEWER })
  mock.addJob({ ...READY, timezone: 'Asia/Tokyo', created_by: MOCK_USERS.admin.id })
  mock.addJob({ ...READY, timezone: 'Asia/Seoul', event_id: 9 })
  const { queryClient } = renderApp(PAGE)
  await waitFor(() => expect(rows()).toHaveLength(2))
  expect(screen.getByText(/列出所有人建立的匯出，無法分辨是由誰建立/)).toBeInTheDocument()
  auth.current = MOCK_USERS.viewer
  void queryClient.invalidateQueries({ queryKey: ['session'] })
  await waitFor(() => expect(rows()).toHaveLength(1))
  expect(await findRow('UTC')).toBeInTheDocument()
  expect(screen.getByText(/只列出你建立的匯出/)).toBeInTheDocument()
})

// ---- 狀態 ----

test('由新到舊列出各種狀態，只有可下載的才有下載按鈕', async () => {
  const { mock } = startReports()
  mock.addJob({ ...EXPIRED, created_at: local(12, 24, 9, 30), timezone: 'Asia/Dubai', total_rows: 412_008, processed_rows: 412_008 })
  mock.addJob({ status: 'failed', failure_reason: 'internal_error', total_rows: 100, processed_rows: 40, timezone: 'Asia/Seoul' })
  mock.addJob({ ...READY, created_at: local(12, 24, 9, 30), timezone: 'Asia/Taipei' })
  mock.addJob({ status: 'running', total_rows: 500_000, processed_rows: 500_000, timezone: 'Asia/Tokyo' })
  mock.addJob({ status: 'running', total_rows: 500_000, processed_rows: 312_000, timezone: 'Asia/Manila' })
  mock.addJob({ status: 'running', timezone: 'Asia/Macau' })
  mock.addJob({ timezone: 'UTC' })
  renderApp(PAGE)
  await findRow('UTC')
  const cells = rows().map((row) =>
    within(row)
      .getAllByRole('cell')
      .slice(1)
      .map((cell) => cell.textContent),
  )
  const kept = expect.stringMatching(/\d\d:\d\d$/)
  expect(cells).toEqual([
    ['UTC', '等待中依建立順序產生', '—', '—', '刪除'],
    ['Asia/Macau', '產生中正在計算訂單筆數', '—', '—', '刪除'],
    ['Asia/Manila', '產生中62%', '312,000／500,000', '—', '刪除'],
    ['Asia/Tokyo', '正在保存檔案再等幾秒即可下載', '500,000', '—', '刪除'],
    ['Asia/Taipei', '可下載完成於 2020/12/24 09:31', '486,210', kept, '下載刪除'],
    ['Asia/Seoul', '失敗系統發生錯誤，請重新匯出', '—', '—', '刪除'],
    ['Asia/Dubai', '已過期檔案已移除，請重新匯出', '412,008', '2020/12/25 09:31', '刪除'],
  ])
  expect(screen.getByRole('progressbar', { name: '產生進度' })).toHaveAttribute('aria-valuenow', '62')
})

test('沒有訂單的匯出不顯示百分比', async () => {
  const { mock } = startReports()
  mock.addJob({ status: 'running', total_rows: 0 })
  renderApp(PAGE)
  const row = await findRow('Asia/Taipei')
  expect(row).toHaveTextContent('正在保存檔案')
  expect(row).not.toHaveTextContent('%')
})

test('頁面開啟期間到達期限時改為已過期', async () => {
  const { mock } = startReports()
  mock.addJob({ ...READY, expires_at: fromNow(3600) })
  renderApp(PAGE)
  expect(await buttonOf('下載')).toBeInTheDocument()
  const sent = recordRequests()
  const now = Date.now
  vi.spyOn(Date, 'now').mockImplementation(() => now() + 3_600_000)
  expect(await screen.findByText('已過期')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /^下載/ })).not.toBeInTheDocument()
  expect(sent).toEqual([])
})

test('以伺服器時間判斷過期，不受電腦的時鐘影響', async () => {
  const { mock, ticketing } = startReports()
  mock.addJob({ ...READY, expires_at: fromNow(3600) })
  server.use(
    http.get(api('/events/1'), () =>
      HttpResponse.json({ ...ticketing.getEvent(MOCK_USERS.admin, 1), server_time: fromNow(7200) }),
    ),
  )
  renderApp(PAGE)
  expect(await findRow('Asia/Taipei')).toHaveTextContent('已過期')
  expect(screen.queryByRole('button', { name: /^下載/ })).not.toBeInTheDocument()
})

test('電腦的時鐘較快時仍可下載', async () => {
  const { mock, ticketing } = startReports()
  mock.addJob({ ...READY, expires_at: fromNow(-3600) })
  server.use(
    http.get(api('/events/1'), () =>
      HttpResponse.json({ ...ticketing.getEvent(MOCK_USERS.admin, 1), server_time: fromNow(-7200) }),
    ),
  )
  const links = recordDownloads()
  const { user } = renderApp(PAGE)
  await user.click(await buttonOf('下載'))
  await waitFor(() => expect(links).toHaveLength(1))
  expect(screen.queryByText('報表已過期')).not.toBeInTheDocument()
})

// ---- 查詢 ----

test('有未完成的匯出時每秒查詢，全部結束後停止', async () => {
  const { mock } = startReports()
  const job = mock.addJob()
  const sent = recordRequests()
  renderApp(PAGE)
  expect(await findRow('Asia/Taipei')).toHaveTextContent('等待中')
  Object.assign(job, { status: 'running', total_rows: 100, processed_rows: 25 })
  expect(await screen.findByText('25%')).toBeInTheDocument()
  job.processed_rows = 50
  expect(await screen.findByText('50%')).toBeInTheDocument()
  mock.finish(job)
  expect(await buttonOf('下載')).toBeInTheDocument()
  const count = sent.length
  await new Promise((resolve) => setTimeout(resolve, 2200))
  expect(sent).toHaveLength(count)
})

test('全部結束時一開始就不查詢，開始匯出後才查詢', async () => {
  const { mock } = startReports()
  mock.addJob({ ...READY, timezone: 'UTC' })
  const sent = recordRequests()
  const { user } = renderApp(PAGE)
  await findRow('UTC')
  await new Promise((resolve) => setTimeout(resolve, 1300))
  expect(sent).toEqual(['GET '])
  await user.click(screen.getByRole('button', { name: '開始匯出' }))
  await findRow('Asia/Taipei')
  const [, job] = mock.jobs
  if (job) mock.finish(job, 3)
  expect(await buttonOf('下載')).toBeInTheDocument()
})

test('更新失敗時保留已顯示的內容，恢復後繼續更新', async () => {
  const { mock } = startReports()
  const job = mock.addJob({ status: 'running', total_rows: 100, processed_rows: 25 })
  renderApp(PAGE)
  await screen.findByText('25%')
  let isDown = true
  server.use(
    http.get(api('/events/1/exports'), () =>
      isDown ? errorResponse(503, 'service_unavailable') : undefined,
    ),
  )
  expect(await screen.findByText('系統暫時無法使用')).toBeInTheDocument()
  expect(screen.getByText('25%')).toBeInTheDocument()
  isDown = false
  mock.finish(job)
  expect(await buttonOf('下載')).toBeInTheDocument()
  expect(screen.queryByText('系統暫時無法使用')).not.toBeInTheDocument()
})

test('沒有未完成的匯出時，更新失敗後也會自動恢復', async () => {
  const { mock } = startReports()
  mock.addJob({ ...READY, timezone: 'UTC' })
  const { user } = renderApp(PAGE)
  await findRow('UTC')
  let isDown = true
  server.use(
    http.post(api('/events/1/exports'), () => {
      mock.addJob()
      return HttpResponse.error()
    }),
    http.get(api('/events/1/exports'), () => (isDown ? errorResponse(409, 'unknown') : undefined)),
  )
  await user.click(screen.getByRole('button', { name: '開始匯出' }))
  await waitFor(() => expect(screen.getAllByRole('alert')).toHaveLength(2))
  isDown = false
  await waitFor(() => expect(rows()).toHaveLength(2), { timeout: 8000 })
  expect(screen.getAllByRole('alert')).toHaveLength(1)
})

test('第一次載入失敗時可重試', async () => {
  const { mock } = startReports()
  mock.addJob(READY)
  server.use(http.get(api('/events/1/exports'), () => errorResponse(409, 'unknown'), { once: true }))
  const { user } = renderApp(PAGE)
  await user.click(await screen.findByRole('button', { name: '再試一次' }))
  expect(await findRow('Asia/Taipei')).toBeInTheDocument()
})

test('載入更多；之後的更新包含每一頁', async () => {
  const { mock } = startReports()
  const oldest = mock.addJob({ status: 'running', total_rows: 100, processed_rows: 10, timezone: 'UTC' })
  for (let i = 0; i < 21; i++) mock.addJob(READY)
  const { user } = renderApp(PAGE)
  await waitFor(() => expect(rows()).toHaveLength(20))
  await user.click(screen.getByRole('button', { name: '載入更多' }))
  await waitFor(() => expect(rows()).toHaveLength(22))
  expect(screen.queryByRole('button', { name: '載入更多' })).not.toBeInTheDocument()
  oldest.processed_rows = 80
  expect(await screen.findByText('80%')).toBeInTheDocument()
  expect(rows()).toHaveLength(22)
})

test.each<[string, boolean, number]>([
  ['成功', true, 26],
  ['失敗', false, 25],
])('「載入更多」期間開始匯出%s時，仍會載入下一頁', async (_, isAccepted, count) => {
  const { mock } = startReports()
  for (let i = 0; i < 25; i++) mock.addJob(READY)
  server.use(
    http.get(api('/events/1/exports'), async ({ request }) => {
      if (new URL(request.url).searchParams.has('cursor')) await delay(500)
      return undefined
    }),
    http.post(api('/events/1/exports'), () =>
      isAccepted ? undefined : errorResponse(503, 'service_unavailable'),
    ),
  )
  const { user } = renderApp(PAGE)
  await user.click(await screen.findByRole('button', { name: '載入更多' }))
  await user.click(screen.getByRole('button', { name: '開始匯出' }))
  await waitFor(() => expect(rows()).toHaveLength(count))
  expect(screen.queryByRole('button', { name: '載入更多' })).not.toBeInTheDocument()
})

test('沒有任何匯出', async () => {
  startReports()
  renderApp(PAGE)
  expect(await screen.findByText('還沒有匯出紀錄')).toBeInTheDocument()
})

// ---- 開始匯出 ----

test('以預設時區開始匯出，新的 job 立即出現在最上方', async () => {
  const { mock } = startReports('viewer')
  mock.addJob({ ...READY, timezone: 'UTC', created_by: VIEWER })
  const { user } = renderApp(PAGE)
  await findRow('UTC')
  // 列表的查詢沒有回應時，仍會顯示回傳的 job
  server.use(http.get(api('/events/1/exports'), () => new Promise<never>(() => undefined)))
  await user.click(screen.getByRole('button', { name: '開始匯出' }))
  expect(await screen.findByText('已開始匯出，完成後即可下載')).toBeInTheDocument()
  expect(rows()).toHaveLength(2)
  expect(rows()[0]).toHaveTextContent('Asia/Taipei等待中')
  expect(rows()[0]).toHaveAttribute('aria-current', 'true')
  expect(rows()[1]).not.toHaveAttribute('aria-current')
})

test('搜尋並選擇其他時區', async () => {
  const { mock } = startReports()
  const { user } = renderApp(PAGE)
  await selectTimezone(user, 'new york', 'America/New_York')
  await user.click(screen.getByRole('button', { name: '開始匯出' }))
  expect(await findRow('America/New_York')).toHaveTextContent('等待中')
  expect(mock.jobs.map(({ timezone }) => timezone)).toEqual(['America/New_York'])
})

test('已有相同的未完成匯出時標示該 job，不多出一筆', async () => {
  const { mock } = startReports()
  mock.addJob({ created_at: local(12, 24, 14, 19) })
  mock.addJob({ timezone: 'UTC' })
  mock.addJob({ timezone: 'Asia/Tokyo' })
  const { user } = renderApp(PAGE)
  await findRow('Asia/Taipei')
  // 已達上限時仍得到既有的 job（P13）
  await user.click(screen.getByRole('button', { name: '開始匯出' }))
  expect(
    await screen.findByText('相同的匯出尚未完成，沒有另外建立：2020/12/24 14:19 建立，Asia/Taipei'),
  ).toBeInTheDocument()
  expect(await findRow('Asia/Taipei')).toHaveAttribute('aria-current', 'true')
  expect(rows()).toHaveLength(3)
})

test('得到既有的匯出時，重新取得列表之前也不重複列出', async () => {
  const { mock } = startReports()
  mock.addJob()
  const { user } = renderApp(PAGE)
  await waitFor(() => expect(rows()).toHaveLength(1))
  server.use(http.get(api('/events/1/exports'), () => delay('infinite')))
  await user.click(screen.getByRole('button', { name: '開始匯出' }))
  await screen.findByText(/相同的匯出尚未完成/)
  expect(rows()).toHaveLength(1)
})

test('切換到另一場活動時，不保留前一場活動的錯誤', async () => {
  const { ticketing } = startReports()
  ticketing.addEvent({ id: 2, title: '另一場' }, [regularZone('A', 1, 1, 1)])
  server.use(http.post(api('/events/1/exports'), () => errorResponse(503, 'service_unavailable')))
  // 先開啟活動 2，切換時才會直接使用快取
  const { user, router } = renderApp('/events/2/reports')
  await screen.findByText('另一場，活動編號 2')
  await act(() => router.navigate(PAGE))
  await screen.findByText(/活動編號 1$/)
  await user.click(screen.getByRole('button', { name: '開始匯出' }))
  await screen.findByText('系統暫時無法使用')
  await act(() => router.navigate('/events/2/reports'))
  await screen.findByText('另一場，活動編號 2')
  expect(screen.queryByText('系統暫時無法使用')).not.toBeInTheDocument()
})

test('達到上限時說明原因，其中一個完成後不再顯示', async () => {
  const { mock } = startReports('viewer')
  const job = mock.addJob({ created_by: VIEWER, timezone: 'UTC' })
  mock.addJob({ created_by: VIEWER, timezone: 'Asia/Tokyo' })
  const { user } = renderApp(PAGE)
  await selectTimezone(user, 'seoul', 'Asia/Seoul')
  await user.click(screen.getByRole('button', { name: '開始匯出' }))
  await screen.findByText('已開始匯出，完成後即可下載')
  // 第 3 個屬於另一場活動，此頁看不到
  Object.assign(mock.jobs[2] ?? {}, { event_id: 9 })
  await waitFor(() => expect(rows()).toHaveLength(2))
  await selectTimezone(user, 'taipei', 'Asia/Taipei')
  await user.click(screen.getByRole('button', { name: '開始匯出' }))
  expect(await screen.findByText('已有 3 個匯出尚未完成')).toBeInTheDocument()
  expect(rows()).toHaveLength(2)
  mock.finish(job)
  await waitFor(() => expect(screen.queryByText('已有 3 個匯出尚未完成')).not.toBeInTheDocument())
  await user.click(screen.getByRole('button', { name: '開始匯出' }))
  expect(await findRow('Asia/Taipei')).toHaveTextContent('等待中')
})

test('匯出由另一個裝置建立，送出時此頁還不知道，其中一個完成後同樣不再顯示已達上限', async () => {
  const { mock } = startReports('viewer')
  const { user } = renderApp(PAGE)
  await screen.findByText('還沒有匯出紀錄')
  const [job] = ['UTC', 'Asia/Tokyo', 'Asia/Seoul'].map((timezone) =>
    mock.addJob({ created_by: VIEWER, timezone }),
  )
  await user.click(screen.getByRole('button', { name: '開始匯出' }))
  await screen.findByText('已有 3 個匯出尚未完成')
  await waitFor(() => expect(rows()).toHaveLength(3))
  expect(screen.getByText('已有 3 個匯出尚未完成')).toBeInTheDocument()
  if (job) mock.finish(job)
  await buttonOf('下載', 'UTC')
  await waitFor(() => expect(screen.queryByText('已有 3 個匯出尚未完成')).not.toBeInTheDocument())
})

test('Admin 達到上限時，其他人的匯出完成不影響說明，全部完成後才不再顯示', async () => {
  const { mock } = startReports('admin')
  const others = mock.addJob({ created_by: VIEWER })
  for (const timezone of ['UTC', 'Asia/Tokyo', 'Asia/Seoul']) {
    mock.addJob({ created_by: MOCK_USERS.admin.id, timezone })
  }
  const { user } = renderApp(PAGE)
  await waitFor(() => expect(rows()).toHaveLength(4))
  await user.click(screen.getByRole('button', { name: '開始匯出' }))
  await screen.findByText('已有 3 個匯出尚未完成')
  mock.finish(others)
  expect(await buttonOf('下載')).toBeInTheDocument()
  expect(screen.getByText('已有 3 個匯出尚未完成')).toBeInTheDocument()
  mock.jobs.forEach((job) => mock.finish(job))
  await waitFor(() => expect(screen.queryByText('已有 3 個匯出尚未完成')).not.toBeInTheDocument())
})

test('再次開始匯出時，不再顯示前一次的訊息', async () => {
  startReports()
  const { user } = renderApp(PAGE)
  await user.click(await screen.findByRole('button', { name: '開始匯出' }))
  await screen.findByText('已開始匯出，完成後即可下載')
  server.use(
    http.post(api('/events/1/exports'), () => errorResponse(429, 'too_many_exports', { limit: 3 })),
  )
  await user.click(screen.getByRole('button', { name: '開始匯出' }))
  await screen.findByText('已有 3 個匯出尚未完成')
  // 沒有關閉時會停留 3 秒
  await waitFor(
    () => expect(screen.queryByText('已開始匯出，完成後即可下載')).not.toBeInTheDocument(),
    { timeout: 1000 },
  )
})

test('後端不支援的時區顯示在欄位下方，改選後消失', async () => {
  const { mock } = startReports()
  mock.rejectedTimezones.add('Asia/Tokyo')
  const { user } = renderApp(PAGE)
  await selectTimezone(user, 'tokyo', 'Asia/Tokyo')
  await user.click(screen.getByRole('button', { name: '開始匯出' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('系統不支援 Asia/Tokyo，請改選其他時區')
  expect(screen.queryByText('有欄位需要修正')).not.toBeInTheDocument()
  await selectTimezone(user, 'utc', 'UTC')
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

test('列表尚未載入就開始匯出時，不會停在建立之前的內容', async () => {
  startReports()
  let isFirst = true
  server.use(
    http.get(api('/events/1/exports'), async () => {
      if (!isFirst) return undefined
      isFirst = false
      await new Promise((resolve) => setTimeout(resolve, 1000))
      return HttpResponse.json({ items: [], next_cursor: null })
    }),
  )
  const { user } = renderApp(PAGE)
  await user.click(await screen.findByRole('button', { name: '開始匯出' }))
  expect(await findRow('Asia/Taipei')).toHaveTextContent('等待中')
})

test('沒有收到建立的回應時，以重新取得的列表顯示', async () => {
  const { mock } = startReports()
  server.use(
    http.post(api('/events/1/exports'), () => {
      mock.addJob()
      return HttpResponse.error()
    }),
  )
  const { user } = renderApp(PAGE)
  await screen.findByText('還沒有匯出紀錄')
  await user.click(screen.getByRole('button', { name: '開始匯出' }))
  expect(await screen.findByText('無法連線到系統')).toBeInTheDocument()
  expect(await findRow('Asia/Taipei')).toHaveTextContent('等待中')
})

// ---- 下載 ----

test('確認仍可下載後，以連結下載', async () => {
  const { mock } = startReports()
  mock.addJob(READY)
  const links = recordDownloads()
  const { user } = renderApp(PAGE)
  const button = await buttonOf('下載')
  const sent = recordRequests()
  await user.click(button)
  await waitFor(() =>
    expect(links).toEqual([
      { path: '/api/v1/events/1/exports/1/file', hasDownload: true, target: '' },
    ]),
  )
  // 檔案由瀏覽器下載，程式不讀取內容
  expect(sent).toEqual(['GET /1'])
})

test.each<[string, (job: ExportJob, remove: () => void) => void, string]>([
  ['被刪除', (_, remove) => remove(), '這份報表已被刪除'],
  ['過期', (job) => Object.assign(job, { expires_at: fromNow(-1) }), '報表已過期'],
])('下載前發現已%s時說明原因，並更新列表', async (_, change, title) => {
  const { mock } = startReports()
  const job = mock.addJob(READY)
  const links = recordDownloads()
  const { user } = renderApp(PAGE)
  const button = await buttonOf('下載')
  change(job, () => mock.remove(job.id))
  await user.click(button)
  expect(await screen.findByText(title)).toBeInTheDocument()
  await waitFor(() => expect(screen.queryByRole('button', { name: /^下載/ })).not.toBeInTheDocument())
  expect(links).toEqual([])
})

test('無法確認時不下載', async () => {
  const { mock } = startReports()
  mock.addJob(READY)
  const links = recordDownloads()
  server.use(http.get(api('/events/1/exports/1'), () => HttpResponse.error()))
  const { user } = renderApp(PAGE)
  await user.click(await buttonOf('下載'))
  expect(await screen.findByText('無法連線到系統')).toBeInTheDocument()
  expect(links).toEqual([])
  expect(await buttonOf('下載')).toBeEnabled()
})

const startExport = (user: ReturnType<typeof renderApp>['user']) =>
  user.click(screen.getByRole('button', { name: '開始匯出' }))
const openAndCancelDelete = async (user: ReturnType<typeof renderApp>['user']) => {
  await user.click(await buttonOf('刪除', 'UTC'))
  await user.click(await screen.findByRole('button', { name: '保留報表' }))
}

test.each([
  ['開始匯出', startExport],
  ['開啟刪除視窗', openAndCancelDelete],
])('確認期間%s，仍會說明無法下載的原因，且不可重複下載', async (_, act) => {
  const { mock } = startReports()
  mock.addJob({ ...READY, timezone: 'UTC' })
  let respond = (): void => undefined
  const isReleased = new Promise<void>((resolve) => (respond = resolve))
  server.use(
    http.get(api('/events/1/exports/1'), async () => {
      await isReleased
      return errorResponse(503, 'service_unavailable')
    }),
  )
  const { user } = renderApp(PAGE)
  await user.click(await buttonOf('下載', 'UTC'))
  await act(user)
  expect(await buttonOf('下載', 'UTC')).toBeDisabled()
  respond()
  expect(await screen.findByText('系統暫時無法使用')).toBeInTheDocument()
})

test.each([
  ['開始匯出', startExport],
  ['開啟刪除視窗', openAndCancelDelete],
])('%s後，不再顯示前一次無法下載的原因', async (_, act) => {
  const { mock } = startReports()
  mock.addJob({ ...READY, timezone: 'UTC' })
  server.use(
    http.get(api('/events/1/exports/1'), () => errorResponse(503, 'service_unavailable')),
  )
  const { user } = renderApp(PAGE)
  await user.click(await buttonOf('下載', 'UTC'))
  await screen.findByText('系統暫時無法使用')
  await act(user)
  await waitFor(() => expect(screen.queryByText('系統暫時無法使用')).not.toBeInTheDocument())
})

// ---- 刪除 ----

test('刪除未完成的匯出，並釋出名額', async () => {
  const { mock } = startReports()
  mock.addJob({ status: 'running', total_rows: 100, processed_rows: 25, created_at: local(12, 24, 14, 19) })
  const { user } = renderApp(PAGE)
  await user.click(await buttonOf('刪除'))
  const dialog = await screen.findByRole('dialog')
  expect(dialog).toHaveTextContent('要停止並刪除這個匯出嗎？')
  expect(dialog).toHaveTextContent('2020/12/24 14:19 建立，Asia/Taipei，產生中')
  expect(dialog).toHaveTextContent('刪除後立即釋出建立者的一個匯出名額')
  expect(dialog).toHaveTextContent('這可能是其他人建立的匯出')
  await user.click(within(dialog).getByRole('button', { name: '停止並刪除' }))
  expect(await screen.findByText('還沒有匯出紀錄')).toBeInTheDocument()
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(mock.jobs).toEqual([])
})

test.each<[string, Partial<MockExport>]>([
  ['可下載', READY],
  ['已過期', EXPIRED],
  ['失敗', { status: 'failed', failure_reason: 'internal_error' }],
])('刪除「%s」的匯出，非 Admin 不提醒其他人', async (state, fields) => {
  const { mock } = startReports('viewer')
  mock.addJob({ ...fields, created_by: VIEWER })
  const { user } = renderApp(PAGE)
  await user.click(await buttonOf('刪除'))
  const dialog = await screen.findByRole('dialog')
  expect(dialog).toHaveTextContent('要刪除這份報表嗎？')
  expect(dialog).toHaveTextContent(`，${state}`)
  expect(dialog).toHaveTextContent('檔案與紀錄會一併刪除')
  expect(dialog).not.toHaveTextContent('其他人建立')
  await user.click(within(dialog).getByRole('button', { name: '刪除報表' }))
  expect(await screen.findByText('還沒有匯出紀錄')).toBeInTheDocument()
})

test('保留時不刪除', async () => {
  const { mock } = startReports()
  mock.addJob(READY)
  const { user } = renderApp(PAGE)
  await user.click(await buttonOf('刪除'))
  await user.click(await screen.findByRole('button', { name: '保留報表' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  expect(mock.jobs).toHaveLength(1)
})

test('以 Esc 取消後，focus 回到原本的刪除按鈕', async () => {
  const { mock } = startReports()
  mock.addJob({ ...READY, timezone: 'UTC' })
  mock.addJob(READY)
  const { user } = renderApp(PAGE)
  for (const timezone of ['UTC', 'Asia/Taipei']) {
    const button = await buttonOf('刪除', timezone)
    button.focus()
    await user.keyboard('{Enter}')
    const dialog = await screen.findByRole('dialog')
    expect(dialog).toHaveTextContent(timezone)
    // jsdom 沒有版面，視窗不會自動取得 focus
    within(dialog).getByRole('button', { name: '保留報表' }).focus()
    await user.keyboard('{Escape}')
    await waitFor(() => expect(button).toHaveFocus())
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  }
})

test('處理中不可重複送出或關閉，點選視窗以外也不會關閉', async () => {
  const { mock } = startReports()
  mock.addJob(READY)
  let respond = (): void => undefined
  const isReleased = new Promise<void>((resolve) => (respond = resolve))
  server.use(http.delete(api('/events/1/exports/1'), () => isReleased.then(() => undefined)))
  const { user } = renderApp(PAGE)
  await user.click(await buttonOf('刪除'))
  const dialog = await screen.findByRole('dialog')
  const outside = dialog.closest('.ant-modal-wrap')
  if (outside === null) throw new Error('找不到視窗的外層')
  await user.click(outside)
  const sent = recordRequests()
  const button = within(dialog).getByRole('button', { name: '刪除報表' })
  await user.click(button)
  await user.click(button)
  await user.keyboard('{Escape}')
  expect(within(dialog).getByRole('button', { name: '保留報表' })).toBeDisabled()
  await delay(500)
  expect(screen.getByRole('dialog')).toBeInTheDocument()
  expect(sent).toEqual(['DELETE /1'])
  respond()
  expect(await screen.findByText('還沒有匯出紀錄')).toBeInTheDocument()
})

test('確認視窗開啟期間完成時，改為已結束的說明', async () => {
  const { mock } = startReports()
  const job = mock.addJob()
  const { user } = renderApp(PAGE)
  await user.click(await buttonOf('刪除'))
  await screen.findByRole('button', { name: '停止並刪除' })
  mock.finish(job)
  expect(await screen.findByRole('button', { name: '刪除報表' })).toBeInTheDocument()
})

test('刪除已完成但沒有收到回應時，列表仍會更新', async () => {
  const { mock } = startReports()
  const job = mock.addJob(READY)
  server.use(
    http.delete(api('/events/:id/exports/:job'), () => {
      mock.remove(job.id)
      return HttpResponse.error()
    }),
  )
  const { user } = renderApp(PAGE)
  await user.click(await buttonOf('刪除'))
  await user.click(await screen.findByRole('button', { name: '刪除報表' }))
  expect(await screen.findByText('還沒有匯出紀錄')).toBeInTheDocument()
})

test('已被其他人刪除時視為成功', async () => {
  const { mock } = startReports()
  const job = mock.addJob(READY)
  const { user } = renderApp(PAGE)
  await user.click(await buttonOf('刪除'))
  mock.remove(job.id)
  await user.click(await screen.findByRole('button', { name: '刪除報表' }))
  expect(await screen.findByText('已刪除匯出')).toBeInTheDocument()
  expect(await screen.findByText('還沒有匯出紀錄')).toBeInTheDocument()
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
})

test('刪除失敗時保留視窗並說明原因，可再試一次', async () => {
  const { mock } = startReports()
  mock.addJob(READY)
  server.use(
    http.delete(api('/events/1/exports/1'), () => errorResponse(503, 'service_unavailable'), {
      once: true,
    }),
  )
  const { user } = renderApp(PAGE)
  await user.click(await buttonOf('刪除'))
  const dialog = within(await screen.findByRole('dialog'))
  await user.click(dialog.getByRole('button', { name: '刪除報表' }))
  expect(await dialog.findByText('系統暫時無法使用')).toBeInTheDocument()
  await user.click(await dialog.findByRole('button', { name: '刪除報表' }))
  expect(await screen.findByText('還沒有匯出紀錄')).toBeInTheDocument()
})

test('刪除失敗後取消，再次開啟時不顯示前一次的原因', async () => {
  const { mock } = startReports()
  mock.addJob(READY)
  server.use(
    http.delete(api('/events/1/exports/1'), () => errorResponse(503, 'service_unavailable')),
  )
  const { user } = renderApp(PAGE)
  await user.click(await buttonOf('刪除'))
  await user.click(await screen.findByRole('button', { name: '刪除報表' }))
  await screen.findByText('系統暫時無法使用')
  await user.click(screen.getByRole('button', { name: '保留報表' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  await user.click(await buttonOf('刪除'))
  expect(await screen.findByRole('dialog')).not.toHaveTextContent('系統暫時無法使用')
})

test('刪除前送出的查詢較晚回應時，不會讓已刪除的匯出重新出現', async () => {
  const { mock } = startReports()
  mock.addJob({ timezone: 'UTC' })
  const { user } = renderApp(PAGE)
  await user.click(await buttonOf('刪除', 'UTC'))
  const stale = { items: structuredClone(mock.jobs), next_cursor: null }
  let respond = (): void => undefined
  // 第一次查詢等到刪除之後才回應，內容為刪除之前的列表；之後的查詢都沒有回應
  let count = 0
  server.use(
    http.get(api('/events/1/exports'), () =>
      count++ > 0
        ? new Promise<never>(() => undefined)
        : new Promise<HttpResponse<string>>((resolve) => {
            respond = () => resolve(HttpResponse.json(stale) as unknown as HttpResponse<string>)
          }),
    ),
  )
  await waitFor(() => expect(count).toBe(1))
  await user.click(await screen.findByRole('button', { name: '停止並刪除' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  respond()
  await new Promise((resolve) => setTimeout(resolve, 200))
  expect(rows()).toHaveLength(0)
})
