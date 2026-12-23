import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { http } from 'msw'
import { expect, test, vi } from 'vitest'

import { emptyPoint } from '@/mocks/monitoring'
import { api, errorResponse } from '@/mocks/http'
import { MOCK_USERS } from '@/mocks/auth'
import { alertOf, metricPoint, startMonitoring } from '@/test/monitoring'
import { renderApp } from '@/test/renderApp'
import { server } from '@/test/server'

const title = () => screen.findByRole('heading', { level: 1 })
const chart = (name: string) => screen.getByRole('region', { name })
const openMonitor = () => renderApp('/admin/monitor')

/** 將時鐘往後撥，不需真的等待。伺服器與瀏覽器同時改變。 */
function passTime(seconds: number) {
  const now = Date.now.bind(Date)
  vi.spyOn(Date, 'now').mockImplementation(() => now() + seconds * 1000)
}

test('正常時顯示每項指標最新的數值與門檻', async () => {
  startMonitoring()
  openMonitor()
  expect(await title()).toHaveTextContent('系統正常，沒有告警')
  expect(chart('購票失敗率')).toHaveTextContent('17.9%')
  expect(chart('系統錯誤率')).toHaveTextContent('0.22%')
  expect(chart('回應延遲')).toHaveTextContent('p5042 msp95446 msp991,222 ms')
  expect(chart('RPS')).toHaveTextContent('1,840')
  expect(chart('即時連線數')).toHaveTextContent('2,000')
  const panel = screen.getByRole('complementary', { name: '告警' })
  expect(panel).toHaveTextContent('目前沒有進行中的告警')
})

test('門檻線使用 API 回傳的門檻', async () => {
  const { mock } = startMonitoring()
  mock.thresholds = { error_rate: 0.03, p95_ms: 750, purchase_failure_rate: 0.55 }
  openMonitor()
  await title()
  expect(chart('購票失敗率')).toHaveTextContent('門檻 55%')
  expect(chart('系統錯誤率')).toHaveTextContent('門檻 3%')
  expect(chart('回應延遲')).toHaveTextContent('p95 門檻 750 ms')
  expect(chart('RPS')).not.toHaveTextContent('門檻')
})

test('每秒更新，沒有流量與沒有下單時不顯示為 0%', async () => {
  const { mock } = startMonitoring()
  openMonitor()
  await title()
  mock.read = (_, at) =>
    metricPoint({ at, rps: 0, error_rate: null, latency_ms: null, purchase_failure_rate: null })
  await waitFor(() => expect(within(chart('RPS')).getByText('0', { selector: 'strong' })).toBeVisible())
  expect(within(chart('購票失敗率')).getByText('—')).toBeVisible()
  expect(within(chart('回應延遲')).getAllByText('—')).toHaveLength(3)
  expect(await title()).toHaveTextContent('系統正常')
})

test('先列出進行中的告警，再列出已結束的，並標示對應的圖表', async () => {
  const { mock } = startMonitoring()
  mock.alerts = [
    alertOf({
      rule: 'purchase_failure_rate',
      target: 'event:3',
      event: { id: 3, title: '冬日星光演唱會' },
      value: 0.82,
      threshold: 0.7,
    }),
    alertOf({ rule: 'background_stalled', target: 'refund_payments', value: 69, threshold: 10 }),
    alertOf({
      rule: 'latency_p95',
      started_at: new Date(2020, 11, 24, 12, 0, 8).toISOString(),
      resolved_at: new Date(2020, 11, 24, 12, 1, 20).toISOString(),
    }),
  ]
  openMonitor()
  expect(await title()).toHaveTextContent('2 項告警進行中：使用者可能買不到票')
  const panel = screen.getByRole('complementary', { name: '告警' })
  const items = within(panel).getAllByRole('listitem').map((item) => item.textContent)
  expect(items).toHaveLength(3)
  expect(items[0]).toContain('冬日星光演唱會目前 82%，超過 70%')
  expect(items[1]).toContain('待執行的退款已等待 69 秒')
  expect(items[2]).toBe('回應延遲過高，全站2020/12/24 12:00:08 至 12:01:20')
  expect(chart('購票失敗率').className).toContain('alerting')
  // 已結束的告警不標示
  expect(chart('回應延遲').className).not.toContain('alerting')

  mock.alerts = []
  await waitFor(async () => expect(await title()).toHaveTextContent('系統正常'))
})

test('進行中的告警超過一頁時不顯示錯誤的數量', async () => {
  const { mock } = startMonitoring()
  mock.alerts = Array.from({ length: 101 }, (_, i) =>
    alertOf({ rule: 'purchase_failure_rate', target: `event:${i}`, event: { id: i, title: `活動 ${i}` } }),
  )
  openMonitor()
  expect(await title()).toHaveTextContent('100+ 項告警進行中')
})

test('所有副本都沒有寫入資料時標示中斷，優先於告警', async () => {
  const { mock } = startMonitoring()
  mock.read = (age, at) => (age < 38 ? emptyPoint(at) : metricPoint({ at }))
  mock.alerts = [alertOf({})]
  openMonitor()
  expect(await title()).toHaveTextContent(/監控資料中斷，以下是 (40|41) 秒前的數值/)
  expect(chart('RPS')).toHaveTextContent('1,840')
  expect(chart('RPS')).toHaveTextContent(/(40|41) 秒沒有資料/)
})

test('剛啟動時標示正在累積資料，完全沒有資料時標示中斷', async () => {
  const { mock } = startMonitoring()
  mock.read = (age, at) => (age > 28 ? emptyPoint(at) : metricPoint({ at }))
  openMonitor()
  expect(await title()).toHaveTextContent('系統剛啟動，正在累積資料')
  expect(chart('RPS')).toHaveTextContent('正在累積資料')
  mock.read = (_, at) => emptyPoint(at)
  await waitFor(async () =>
    expect(await title()).toHaveTextContent('監控資料中斷，最近 5 分鐘沒有任何資料'),
  )
})

test.each(['/admin/metrics', '/admin/alerts'])(
  '%s 失敗時保留先前的內容並標示中斷，恢復後回到正常',
  async (path) => {
    startMonitoring()
    openMonitor()
    expect(await title()).toHaveTextContent('系統正常')
    let isFailing = true
    server.use(
      http.get(api(path), () => (isFailing ? errorResponse(503, 'service_unavailable') : undefined)),
    )
    passTime(30)
    // 撥動時鐘後，正常的端點在下一次更新前也會短暫顯示為中斷，因此等待更新之後才檢查
    await new Promise((resolve) => setTimeout(resolve, 2500))
    expect(await title()).toHaveTextContent(/監控資料中斷，以下是 3\d 秒前的數值/)
    isFailing = false
    await waitFor(async () => expect(await title()).toHaveTextContent('系統正常'))
  },
)

test('一開始就無法取得時顯示錯誤，恢復後自動顯示', async () => {
  startMonitoring()
  let isFailing = true
  server.use(
    http.get(api('/admin/metrics'), () =>
      isFailing ? errorResponse(503, 'service_unavailable') : undefined,
    ),
  )
  openMonitor()
  expect(await screen.findByRole('alert')).toHaveTextContent('系統暫時無法使用')
  isFailing = false
  expect(await title()).toHaveTextContent('系統正常')
})

test('指向圖表時，所有圖表顯示同一時間的數值', async () => {
  const { mock } = startMonitoring()
  mock.read = (age, at) => metricPoint({ at, rps: 1000 + age, connections: 5000 + age })
  openMonitor()
  await title()
  const plot = within(chart('RPS')).getByRole('img')
  // jsdom 沒有版面。繪圖區為 52～352
  vi.spyOn(plot, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, 358, 160))
  fireEvent.pointerMove(plot, { clientX: 52 })
  expect(chart('RPS')).toHaveTextContent('1,299')
  expect(chart('即時連線數')).toHaveTextContent('5,299')
  expect(screen.getByText(/指向的時間/)).toBeVisible()
  fireEvent.pointerMove(plot, { clientX: 9999 })
  expect(chart('即時連線數')).toHaveTextContent('5,000')
  fireEvent.pointerLeave(plot)
  expect(screen.getByText(/最後更新/)).toBeVisible()
})

test.each(['user', 'viewer'] as const)('%s 看不到連結，也不送出請求', async (role) => {
  startMonitoring(role)
  const requested = vi.fn()
  server.events.on('request:start', ({ request }) => requested(new URL(request.url).pathname))
  openMonitor()
  expect(await screen.findByRole('alert')).toHaveTextContent('沒有權限')
  expect(screen.queryByRole('link', { name: '監控' })).not.toBeInTheDocument()
  expect(requested.mock.calls.flat()).toEqual(['/api/v1/auth/me'])
  server.events.removeAllListeners()
})

test('操作期間不再是 Admin 時不保留資料，並停止更新', async () => {
  const { auth } = startMonitoring()
  const requested = vi.fn()
  server.events.on('request:start', requested)
  openMonitor()
  await title()
  expect(screen.getByRole('link', { name: '監控' })).toBeVisible()
  auth.current = { ...MOCK_USERS.admin, role: 'user' }
  expect(await screen.findByText('沒有權限執行此操作')).toBeVisible()
  expect(screen.queryByRole('region', { name: 'RPS' })).not.toBeInTheDocument()
  // 兩個端點都得到拒絕之後
  await new Promise((resolve) => setTimeout(resolve, 1200))
  requested.mockClear()
  await new Promise((resolve) => setTimeout(resolve, 1500))
  expect(requested).not.toHaveBeenCalled()
  server.events.removeAllListeners()
})
