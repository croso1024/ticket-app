import { focusManager } from '@tanstack/react-query'
import { act, screen, waitFor, within } from '@testing-library/react'
import { delay, http, HttpResponse } from 'msw'
import { expect, onTestFinished, test } from 'vitest'

import type { Order, OrderContent, OrderStatus, PaymentStatus } from '@/api/types'
import { MOCK_USERS } from '@/mocks/auth'
import { api, errorResponse } from '@/mocks/http'
import { regularZone } from '@/mocks/ticketing'
import { renderApp } from '@/test/renderApp'
import { server } from '@/test/server'
import { fromNow, placeOrder, startTicketing } from '@/test/ticketing'

const { admin, user: buyer } = MOCK_USERS
const other = { id: 42, email: 'other@example.com', role: 'user' } as const

type User = ReturnType<typeof renderApp>['user']

const rows = () => screen.queryAllByRole('row').slice(1)
const orderLinks = () => rows().map((row) => within(row).getByRole('link').textContent)
const loadedRows = async (count: number) => {
  await waitFor(() => expect(rows().filter((row) => within(row).queryByRole('link'))).toHaveLength(count))
  return rows()
}

/** 記錄符合的請求，回傳路徑之後的內容。 */
function recordRequests(path: string) {
  const requests: string[] = []
  const record = ({ request }: { request: Request }) => {
    const url = new URL(request.url)
    if (url.pathname.endsWith(path)) requests.push(url.search)
  }
  server.events.on('request:start', record)
  onTestFinished(() => server.events.removeAllListeners())
  return requests
}

function returnToTab() {
  onTestFinished(() => focusManager.setFocused(undefined))
  act(() => {
    focusManager.setFocused(false)
    focusManager.setFocused(true)
  })
}

const toggleStatus = async (user: User, ...names: string[]) => {
  await user.click(screen.getByRole('combobox', { name: '訂單狀態' }))
  // 已選取的狀態也會顯示在輸入框內，因此只選擇選單內的項目
  const selector = '.ant-select-item-option-content'
  for (const name of names) await user.click(await screen.findByText(name, { selector }))
}

// ---- 權限與導覽 ----

test.each(['user', 'viewer'] as const)('%s 無法進入訂單管理，也沒有連結', async (role) => {
  startTicketing(role)
  const requests = recordRequests('/admin/orders')
  renderApp('/admin/orders')
  expect(await screen.findByText('沒有權限執行此操作')).toBeInTheDocument()
  expect(screen.queryByRole('link', { name: '訂單管理' })).not.toBeInTheDocument()
  expect(requests).toEqual([])
})

test.each([
  ['admin', ['監控', '活動', '我的訂單', '訂單管理', '使用者', '日誌查詢']],
  ['user', ['活動', '我的訂單']],
  ['viewer', ['活動']],
] as const)('%s 的導覽順序', async (role, names) => {
  startTicketing(role)
  renderApp('/events')
  const links = within(await screen.findByRole('navigation')).getAllByRole('link')
  expect(links.map((link) => link.textContent)).toEqual(names)
})

const currentLinks = () =>
  within(screen.getByRole('navigation'))
    .queryAllByRole('link', { current: 'page' })
    .map((link) => link.textContent)

test.each([
  ['admin', '他人', other, '訂單管理'],
  ['admin', '自己', admin, '我的訂單'],
  ['user', '自己', buyer, '我的訂單'],
] as const)('%s 查看%s的訂單時，反白正確的項目', async (role, _, owner, name) => {
  const { mock } = startTicketing(role)
  renderApp(`/orders/${placeOrder(mock, 1, 'A', owner).id}`)
  await screen.findByRole('timer')
  expect(currentLinks()).toEqual([name])
})

test.each([
  ['/admin/orders', '訂單管理'],
  ['/orders', '我的訂單'],
])('Admin 開啟 %s 時反白%s', async (path, name) => {
  startTicketing('admin')
  renderApp(path)
  await waitFor(() => expect(currentLinks()).toEqual([name]))
})

test('取得他人的訂單之前，不誤標為我的訂單', async () => {
  const { mock } = startTicketing('admin')
  const order = placeOrder(mock)
  server.use(http.get(api('/orders/:id'), () => delay('infinite')))
  renderApp(`/orders/${order.id}`)
  await screen.findByRole('navigation')
  expect(currentLinks()).toEqual([])
})

// ---- 列表與篩選 ----

test('列出所有人的訂單，由新到舊', async () => {
  const { mock } = startTicketing('admin')
  const [first, second, third] = [
    placeOrder(mock, 2),
    placeOrder(mock, 1, 'B', other),
    placeOrder(mock, 1, 'A', admin),
  ]
  renderApp('/admin/orders')
  const [, otherRow, buyerRow] = await loadedRows(3)
  expect(orderLinks()).toEqual([third.id, second.id, first.id].map(String))
  expect(otherRow).toHaveTextContent('冬日星光演唱會編號 1other@example.com編號 42B 區 1 排 1 號NT$3,161')
  // 相同一排的座位合併
  expect(buyerRow).toHaveTextContent('user@example.com編號 2A 區 1 排 1、2 號NT$10,080等待付款')
})

const STATUS_CASES: [OrderStatus, PaymentStatus | null, string][] = [
  ['pending_payment', null, '等待付款'],
  ['pending_payment', 'failed', '等待付款前次付款失敗'],
  ['payment_processing', 'processing', '付款處理中'],
  ['paid', 'succeeded', '已付款'],
  ['expired', null, '已逾時'],
  ['expired', 'failed', '已逾時'],
  ['expired', 'processing', '已逾時正在確認付款結果'],
  ['expired', 'refund_pending', '已逾時退款處理中'],
  ['expired', 'refunded', '已逾時已全額退款'],
  ['cancelled', null, '已取消'],
  ['cancelled', 'failed', '已取消'],
  ['cancelled', 'refund_pending', '已取消退款處理中'],
  ['cancelled', 'refunded', '已取消已全額退款'],
]

const withState = (order: OrderContent, status: OrderStatus, payment: PaymentStatus | null) => ({
  ...order,
  status,
  payment: payment && { id: 1, status: payment },
})

test('狀態顯示訂單的 status，付款的情況位於第二行', async () => {
  const { mock } = startTicketing('admin')
  const order = placeOrder(mock)
  const items = STATUS_CASES.map(([status, payment], index) => ({
    ...withState(order, status, payment),
    id: 100 + index,
    // 期限已過也不自行推斷，仍依 status 顯示
    hold_expires_at: fromNow(-10),
  }))
  server.use(
    http.get(api('/admin/orders'), () =>
      HttpResponse.json({ items, next_cursor: null, server_time: fromNow(0) }),
    ),
  )
  renderApp('/admin/orders')
  const cells = (await loadedRows(items.length)).map((row) => row.lastElementChild?.textContent)
  expect(cells).toEqual(STATUS_CASES.map(([, , text]) => text))
})

test('篩選活動、使用者與多個狀態，並存放在網址', async () => {
  const { mock } = startTicketing('admin')
  mock.addEvent({ id: 9, title: '週末喜劇之夜' }, [regularZone('A', 600, 1, 9)])
  const inOther = mock.createOrder(other, { event_id: 9, zone_code: 'A', quantity: 1 }, 'x').order
  const cancelled = placeOrder(mock, 1, 'A', other)
  mock.cancelOrder(other, cancelled.id)
  const pending = placeOrder(mock, 1, 'A', other)
  const paid = placeOrder(mock, 1)
  mock.startPayment(buyer, paid.id)
  await waitFor(() => expect(mock.getOrder(buyer, paid.id).status).toBe('paid'))
  const requests = recordRequests('/admin/orders')

  const { user, currentPath } = renderApp('/admin/orders')
  await loadedRows(4)
  // 前後的空白通常來自複製貼上
  await user.type(screen.getByRole('searchbox', { name: '活動編號' }), ' 1 {Enter}')
  await loadedRows(3)
  expect(currentPath()).toBe('/admin/orders?event_id=1')
  await toggleStatus(user, '已取消', '已付款')
  await waitFor(() => expect(orderLinks()).toEqual([paid.id, cancelled.id].map(String)))
  expect(requests.at(-1)).toBe('?event_id=1&status=paid&status=cancelled')
  expect(new URLSearchParams(currentPath().split('?')[1]).getAll('status').toSorted()).toEqual([
    'cancelled',
    'paid',
  ])

  // 沒有按下 Enter，離開輸入框時也會套用
  await user.type(screen.getByRole('searchbox', { name: '使用者編號' }), '42')
  await user.tab()
  await waitFor(() => expect(orderLinks()).toEqual([String(cancelled.id)]))
  expect(requests.at(-1)).toBe('?event_id=1&user_id=42&status=paid&status=cancelled')

  await user.clear(screen.getByRole('searchbox', { name: '活動編號' }))
  await user.tab()
  await waitFor(() => expect(currentPath()).not.toContain('event_id'))
  await toggleStatus(user, '已取消', '已付款')
  await waitFor(() =>
    expect(orderLinks()).toEqual([pending.id, cancelled.id, inOther.id].map(String)),
  )
  expect(currentPath()).toBe('/admin/orders?user_id=42')
})

test.each([
  ['訂單狀態', 'status=pending_payment', '.ant-select-clear'],
  ['活動編號', 'event_id=1', '.ant-input-clear-icon'],
])('輸入使用者編號後直接清除「%s」，兩者都會套用', async (_, search, clearSelector) => {
  const { mock } = startTicketing('admin')
  placeOrder(mock, 1)
  const order = placeOrder(mock, 1, 'A', other)
  const { user, currentPath } = renderApp(`/admin/orders?${search}`)
  await loadedRows(2)
  await user.type(screen.getByRole('searchbox', { name: '使用者編號' }), '42')
  await user.click(document.querySelector(clearSelector) as HTMLElement)
  await waitFor(() => expect(currentPath()).toBe('/admin/orders?user_id=42'))
  await waitFor(() => expect(orderLinks()).toEqual([String(order.id)]))
})

test('由網址還原篩選，忽略不存在與重複的狀態', async () => {
  const { mock } = startTicketing('admin')
  placeOrder(mock, 1)
  mock.cancelOrder(other, placeOrder(mock, 1, 'A', other).id)
  const requests = recordRequests('/admin/orders')
  renderApp('/admin/orders?user_id=42&event_id=1&status=cancelled&status=refunded&status=cancelled')
  await loadedRows(1)
  expect(requests).toEqual(['?event_id=1&user_id=42&status=cancelled'])
  expect(screen.getByRole('searchbox', { name: '活動編號' })).toHaveValue('1')
  expect(screen.getByRole('searchbox', { name: '使用者編號' })).toHaveValue('42')
  expect(screen.getAllByTitle('已取消')).toHaveLength(1)
})

test.each(['0', '-1', '1.5', '１２', 'abc', '9223372036854775808'])(
  '編號為 %s 時說明原因，且不送出請求',
  async (value) => {
    const { mock } = startTicketing('admin')
    placeOrder(mock)
    const requests = recordRequests('/admin/orders')
    const { user } = renderApp(`/admin/orders?${new URLSearchParams({ event_id: value })}`)
    expect(await screen.findByRole('alert')).toHaveTextContent('活動編號必須是正整數')
    expect(screen.getByRole('searchbox', { name: '活動編號' })).toHaveValue(value)
    // 不可顯示沒有篩選的結果
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
    expect(requests).toEqual([])

    await user.clear(screen.getByRole('searchbox', { name: '活動編號' }))
    await user.type(screen.getByRole('searchbox', { name: '活動編號' }), '1{Enter}')
    await loadedRows(1)
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(requests).toEqual(['?event_id=1'])
  },
)

test('輸入不合法的使用者編號時，不顯示先前的結果', async () => {
  const { mock } = startTicketing('admin')
  placeOrder(mock)
  const requests = recordRequests('/admin/orders')
  const { user } = renderApp('/admin/orders')
  await loadedRows(1)
  await user.type(screen.getByRole('searchbox', { name: '使用者編號' }), 'user@example.com{Enter}')
  expect(await screen.findByRole('alert')).toHaveTextContent('使用者編號必須是正整數')
  expect(screen.queryByRole('table')).not.toBeInTheDocument()
  expect(requests).toEqual([''])
  // 可直接以鍵盤修正
  expect(screen.getByRole('searchbox', { name: '使用者編號' })).toHaveFocus()
})

test('返回前一個篩選時，輸入框的內容與結果一致', async () => {
  const { mock } = startTicketing('admin')
  placeOrder(mock)
  const { user, router } = renderApp('/admin/orders')
  await loadedRows(1)
  await user.type(screen.getByRole('searchbox', { name: '活動編號' }), '999{Enter}')
  await screen.findByText('沒有符合條件的訂單')
  await act(() => router.navigate(-1))
  await loadedRows(1)
  expect(screen.getByRole('searchbox', { name: '活動編號' })).toHaveValue('')
})

test('改變篩選後，取得結果之前標示為載入中，且不可載入更多', async () => {
  const { mock } = startTicketing('admin')
  placeMany(mock, 21)
  const own = placeOrder(mock)
  const { user } = renderApp('/admin/orders')
  await loadedRows(20)
  expect(screen.getByRole('button', { name: '載入更多' })).toBeInTheDocument()

  let respond = () => {}
  const isReady = new Promise<void>((resolve) => (respond = resolve))
  server.use(http.get(api('/admin/orders'), () => isReady))
  await user.type(screen.getByRole('searchbox', { name: '使用者編號' }), '2{Enter}')
  // 此時仍是先前的結果，只能由載入中得知
  await waitFor(() => expect(document.querySelector('.ant-spin-spinning')).toBeInTheDocument())
  expect(rows().length).toBeGreaterThan(1)
  expect(screen.queryByRole('button', { name: '載入更多' })).not.toBeInTheDocument()

  respond()
  await waitFor(() => expect(orderLinks()).toEqual([String(own.id)]))
  expect(document.querySelector('.ant-spin-spinning')).not.toBeInTheDocument()
})

test('只有一頁時，切回分頁會更新', async () => {
  const { mock } = startTicketing('admin')
  const order = placeOrder(mock)
  renderApp('/admin/orders')
  expect((await loadedRows(1))[0]).toHaveTextContent('等待付款')
  mock.cancelOrder(buyer, order.id)
  returnToTab()
  await waitFor(() => expect(rows()[0]).toHaveTextContent('已取消'))
})

test('沒有符合條件的訂單', async () => {
  startTicketing('admin')
  renderApp('/admin/orders?event_id=999')
  expect(await screen.findByText('沒有符合條件的訂單')).toBeInTheDocument()
})

test('無法取得訂單時可再試一次', async () => {
  const { mock } = startTicketing('admin')
  placeOrder(mock)
  let isBroken = true
  server.use(
    http.get(api('/admin/orders'), () => (isBroken ? errorResponse(403, 'something_new') : undefined)),
  )
  const { user } = renderApp('/admin/orders')
  expect(await screen.findByRole('alert')).toHaveTextContent('系統發生錯誤')
  isBroken = false
  await user.click(screen.getByRole('button', { name: '再試一次' }))
  await loadedRows(1)
})

/** 已取消的訂單不占用額度，因此可建立很多筆。 */
function placeMany(mock: ReturnType<typeof startTicketing>['mock'], count: number) {
  for (let i = 0; i < count; i++) mock.cancelOrder(other, placeOrder(mock, 1, 'A', other).id)
}

test('載入更多時沿用篩選，且不會自動重新載入所有頁', async () => {
  const { mock } = startTicketing('admin')
  // 處理中的訂單在「我的訂單」會每秒重新取得
  mock.paymentDelayMs = 60_000
  placeMany(mock, 24)
  mock.startPayment(other, placeOrder(mock, 1, 'A', other).id)
  const requests = recordRequests('/admin/orders')
  const { user } = renderApp('/admin/orders?user_id=42')
  await loadedRows(20)
  await user.click(screen.getByRole('button', { name: '載入更多' }))
  await loadedRows(25)
  expect(new Set(orderLinks()).size).toBe(25)
  expect(screen.queryByRole('button', { name: '載入更多' })).not.toBeInTheDocument()
  expect(requests).toEqual(['?user_id=42', '?user_id=42&cursor=20'])

  returnToTab()
  await new Promise((resolve) => setTimeout(resolve, 1500))
  expect(requests).toHaveLength(2)
})

test('載入更多失敗時保留已載入的訂單', async () => {
  const { mock } = startTicketing('admin')
  placeMany(mock, 21)
  const { user } = renderApp('/admin/orders')
  await loadedRows(20)
  server.use(http.get(api('/admin/orders'), () => errorResponse(403, 'something_new')))
  await user.click(screen.getByRole('button', { name: '載入更多' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('系統發生錯誤')
  await loadedRows(20)
})

// ---- 查看他人的訂單 ----

const SALE_ENDS_AT = new Date(2030, 11, 31, 18, 0).toISOString()
const PAID = '代為取消時會全額退款，包含服務費。'

interface OthersCase {
  status: OrderStatus
  payment: PaymentStatus | null
  order?: Partial<Order>
  title: string
  body: string
  button?: string
  isLocked?: boolean
  amountLabel?: string
}

// 依設計稿「管理員看到的各種訂單狀態」的順序
const OTHERS_CASES: OthersCase[] = [
  {
    status: 'paid',
    payment: 'succeeded',
    title: '已付款',
    amountLabel: '付款金額',
    body: `售票結束（2030/12/31 18:00）前，購買人可以自行取消。${PAID}`,
    button: '代為取消並退款',
  },
  {
    status: 'paid',
    payment: 'succeeded',
    order: { event: { id: 1, title: '冬日星光演唱會', sale_ends_at: fromNow(-60) } },
    title: '已付款，售票已結束',
    amountLabel: '付款金額',
    body: `購買人已無法自行取消，只能由管理員代為處理。${PAID}`,
    button: '代為取消並退款',
  },
  {
    status: 'pending_payment',
    payment: null,
    title: '等待購買人付款',
    body: '只有購買人可以付款，逾時後座位會自動釋出。',
    button: '代為取消',
  },
  {
    status: 'pending_payment',
    payment: 'failed',
    title: '付款失敗，等待購買人重試',
    body: '座位仍為購買人保留，但期限不會延長。',
    button: '代為取消',
  },
  {
    status: 'payment_processing',
    payment: 'processing',
    title: '付款處理中',
    body: '等待付款結果期間無法取消訂單。',
    button: '等待付款結果',
    isLocked: true,
  },
  {
    status: 'pending_payment',
    payment: null,
    order: { hold_expires_at: fromNow(-1) },
    title: '保留時間已到',
    body: '正在向系統確認訂單狀態，請稍候。',
    button: '確認中',
    isLocked: true,
  },
  {
    status: 'expired',
    payment: 'processing',
    title: '訂單已逾時，正在確認付款結果',
    body: '座位已釋出。若這筆付款已扣款，系統會自動全額退款，不需要處理。',
  },
  {
    status: 'expired',
    payment: 'refund_pending',
    title: '訂單已逾時，退款處理中',
    amountLabel: '退款金額',
    body: '座位已釋出。退款會自動完成，若暫時失敗，系統會持續重試。',
  },
  {
    status: 'cancelled',
    payment: 'refund_pending',
    title: '訂單已取消，退款處理中',
    amountLabel: '退款金額',
    body: '座位已釋出。退款會自動完成，若暫時失敗，系統會持續重試。',
  },
  {
    status: 'cancelled',
    payment: 'refunded',
    title: '訂單已取消，已全額退款',
    amountLabel: '退款金額',
    body: '這筆訂單已結束，購買人的購票額度已恢復。',
  },
  {
    status: 'expired',
    payment: 'failed',
    title: '訂單已逾時',
    body: '購買人未在期限內完成付款，座位已釋出。沒有扣款，購票額度已恢復。',
  },
  {
    status: 'cancelled',
    payment: null,
    title: '訂單已取消',
    body: '座位已釋出。沒有扣款，購買人的購票額度已恢復。',
  },
]

test.each(OTHERS_CASES)(
  'Admin 查看他人的訂單：$title',
  async ({ status, payment, order, title, body, button, isLocked, amountLabel }) => {
    const { mock } = startTicketing('admin')
    const placed = placeOrder(mock)
    server.use(
      http.get(api('/orders/:id'), () =>
        HttpResponse.json({
          ...withState(placed, status, payment),
          event: { ...placed.event, sale_ends_at: SALE_ENDS_AT },
          ...order,
          server_time: fromNow(0),
        }),
      ),
    )
    renderApp(`/orders/${placed.id}`)
    expect(await screen.findByRole('heading', { name: title })).toBeInTheDocument()
    expect(screen.getByText(body)).toBeInTheDocument()
    expect(screen.getByText(/購買人 user@example.com/)).toBeInTheDocument()
    if (amountLabel) expect(screen.getByText(amountLabel)).toBeInTheDocument()

    const page = within(screen.getByRole('main'))
    // 只有代為取消，沒有付款
    const buttons = page.queryAllByRole('button')
    expect(buttons.map((item) => item.textContent)).toEqual(button ? [button] : [])
    if (isLocked) expect(buttons[0]).toBeDisabled()
    else if (button) expect(buttons[0]).toBeEnabled()
    // 沒有給購買人的文字與連結
    expect(page.getAllByRole('link').map((link) => link.textContent)).toEqual(['返回訂單管理'])
    expect(screen.getByRole('main')).not.toHaveTextContent(/請聯絡管理員|重新選位|你/)
  },
)

test('Admin 查看自己的訂單時，與一般使用者相同', async () => {
  const { mock } = startTicketing('admin')
  const order = placeOrder(mock, 2, 'A', admin)
  const { user } = renderApp(`/orders/${order.id}`)
  expect(await screen.findByRole('heading', { name: '座位已鎖定，等待付款' })).toBeInTheDocument()
  expect(screen.queryByRole('link', { name: '返回訂單管理' })).not.toBeInTheDocument()
  expect(screen.queryByText(/購買人/)).not.toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: '付款 NT$10,080' }))
  expect(await screen.findByRole('heading', { name: '購票完成' })).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: '取消並退款' }))
  expect(screen.getByText('將退款 NT$10,080，座位會立即釋出。要取消嗎？')).toBeInTheDocument()
  await confirmCancel(user)
  expect(await screen.findByRole('link', { name: '重新選位' })).toBeInTheDocument()
})

// ---- 代為取消 ----

/** 確認按鈕短暫延遲後才可按下。 */
async function confirmCancel(user: User) {
  await waitFor(() => expect(screen.getByRole('button', { name: '確定取消' })).toBeEnabled())
  await user.click(screen.getByRole('button', { name: '確定取消' }))
}

async function payFor(mock: ReturnType<typeof startTicketing>['mock'], id: number) {
  mock.startPayment(buyer, id)
  await waitFor(() => expect(mock.getOrder(buyer, id).status).toBe('paid'))
}

test('Admin 自己已付款的訂單，售票結束後仍可取消', async () => {
  const { mock } = startTicketing('admin')
  const order = placeOrder(mock, 1, 'A', admin)
  mock.startPayment(admin, order.id)
  await waitFor(() => expect(mock.getOrder(admin, order.id).status).toBe('paid'))
  mock.endSale(1)
  renderApp(`/orders/${order.id}`)
  expect(await screen.findByRole('button', { name: '取消並退款' })).toBeEnabled()
})

test('代為取消未付款的訂單，須再次確認，可選擇保留', async () => {
  const { mock } = startTicketing('admin')
  const order = placeOrder(mock)
  const { user } = renderApp(`/orders/${order.id}`)
  await user.click(await screen.findByRole('button', { name: '代為取消' }))
  expect(screen.getByText('取消後座位會立即釋出。要代為取消嗎？')).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: '保留訂單' }))
  expect(mock.getOrder(buyer, order.id).status).toBe('pending_payment')

  await user.click(screen.getByRole('button', { name: '代為取消' }))
  await confirmCancel(user)
  expect(await screen.findByRole('heading', { name: '訂單已取消' })).toBeInTheDocument()
  expect(mock.getOrder(buyer, order.id).status).toBe('cancelled')
})

test.each([
  ['admin', '代為取消'],
  ['user', '取消訂單'],
] as const)('%s 以鍵盤操作「%s」的確認時，focus 不會遺失', async (role, name) => {
  const { mock } = startTicketing(role)
  const { user } = renderApp(`/orders/${placeOrder(mock).id}`)
  const ask = async () => {
    screen.getByRole('button', { name }).focus()
    await user.keyboard('{Enter}')
    expect(screen.getByRole('button', { name: '保留訂單' })).toHaveFocus()
  }
  await screen.findByRole('button', { name })
  await ask()
  await user.keyboard('{Enter}')
  expect(screen.getByRole('button', { name })).toHaveFocus()

  // 沒有送達時可再試一次
  server.use(http.post(api('/orders/:id/cancel'), () => HttpResponse.error(), { once: true }))
  await ask()
  await waitFor(() => expect(screen.getByRole('button', { name: '確定取消' })).toBeEnabled())
  await user.tab({ shift: true })
  await user.keyboard('{Enter}')
  await screen.findByText('無法連線到系統')
  await waitFor(() => expect(screen.getByRole('button', { name })).toHaveFocus())

  await ask()
  await waitFor(() => expect(screen.getByRole('button', { name: '確定取消' })).toBeEnabled())
  await user.tab({ shift: true })
  await user.keyboard('{Enter}')
  await waitFor(() => expect(screen.getByRole('heading', { name: '訂單已取消' })).toHaveFocus())
})

test('售票結束後仍可代為取消已付款的訂單，返回後保留篩選並更新列表', async () => {
  const { mock } = startTicketing('admin')
  const order = placeOrder(mock)
  await payFor(mock, order.id)
  mock.endSale(1)
  const { user, currentPath } = renderApp('/admin/orders?event_id=1&user_id=2')
  const [before] = await loadedRows(1)
  expect(before).toHaveTextContent('已付款')
  await user.click(screen.getByRole('link', { name: String(order.id) }))

  expect(await screen.findByRole('heading', { name: '已付款，售票已結束' })).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: '代為取消並退款' }))
  expect(
    screen.getByText('將退款 NT$10,080 給購買人，座位會立即釋出。要代為取消嗎？'),
  ).toBeInTheDocument()
  await confirmCancel(user)
  expect(await screen.findByRole('heading', { name: '訂單已取消，退款處理中' })).toBeInTheDocument()

  // 列表不會定時更新，因此先等待退款完成
  await waitFor(() => expect(mock.getOrder(buyer, order.id).payment?.status).toBe('refunded'))
  await user.click(screen.getByRole('link', { name: '返回訂單管理' }))
  expect(currentPath()).toBe('/admin/orders?event_id=1&user_id=2')
  await waitFor(() => expect(rows()[0]).toHaveTextContent('已取消已全額退款'))
})

test('直接開啟他人的訂單時，返回沒有篩選的列表', async () => {
  const { mock } = startTicketing('admin')
  renderApp(`/orders/${placeOrder(mock).id}`)
  expect(await screen.findByRole('link', { name: '返回訂單管理' })).toHaveAttribute(
    'href',
    '/admin/orders',
  )
})

test('取消後，兩種列表的快取都視為過期', async () => {
  const { mock } = startTicketing('admin')
  const order = placeOrder(mock)
  const { user, queryClient } = renderApp('/orders')
  await user.click(await screen.findByRole('link', { name: '訂單管理' }))
  await loadedRows(1)
  await user.click(screen.getByRole('link', { name: String(order.id) }))
  await user.click(await screen.findByRole('button', { name: '代為取消' }))
  await confirmCancel(user)
  await screen.findByRole('heading', { name: '訂單已取消' })
  const lists = queryClient.getQueryCache().findAll({ queryKey: ['orders', 'list'] })
  expect(lists.map(({ state }) => state.isInvalidated)).toEqual([true, true])
})

test('按下代為取消時購買人已付款，改為確認退款的內容', async () => {
  const { mock } = startTicketing('admin')
  const order = placeOrder(mock)
  const { user } = renderApp(`/orders/${order.id}`)
  const button = await screen.findByRole('button', { name: '代為取消' })
  await payFor(mock, order.id)
  // 最新的狀態在確認按鈕可以按下之後才送達
  server.use(http.get(api('/orders/:id'), () => delay(1500)))
  await user.click(button)
  await waitFor(() => expect(screen.getByRole('button', { name: '確定取消' })).toBeEnabled())
  expect(screen.getByText('取消後座位會立即釋出。要代為取消嗎？')).toBeInTheDocument()
  expect(await screen.findByText(/^將退款 NT\$10,080 給購買人/)).toBeInTheDocument()
  // 內容改變後重新延遲，避免依先前的內容按下
  expect(screen.getByRole('button', { name: '確定取消' })).toBeDisabled()
  expect(mock.getOrder(buyer, order.id).status).toBe('paid')
})

test('確認期間購買人完成付款時不取消，須重新確認退款', async () => {
  const { mock } = startTicketing('admin')
  const order = placeOrder(mock)
  const cancels = recordRequests(`/orders/${order.id}/cancel`)
  const { user } = await openConfirmation(order)
  await payFor(mock, order.id)
  // 等待付款時不會定時更新，因此仍是未付款的內容
  expect(screen.getByText('取消後座位會立即釋出。要代為取消嗎？')).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: '確定取消' }))
  expect(await screen.findByRole('alert')).toHaveTextContent(
    '這次沒有取消訂單購買人剛才已完成付款，取消時需要全額退款。畫面已更新為最新狀態。',
  )
  expect(screen.getByRole('heading', { name: '已付款' })).toBeInTheDocument()
  expect(cancels).toEqual([])
  expect(mock.getOrder(buyer, order.id).status).toBe('paid')

  await user.click(await screen.findByRole('button', { name: '代為取消並退款' }))
  expect(screen.getByText(/^將退款 NT\$10,080 給購買人/)).toBeInTheDocument()
  await confirmCancel(user)
  expect(await screen.findByRole('heading', { name: /^訂單已取消/ })).toBeInTheDocument()
  expect(cancels).toHaveLength(1)
})

test('確認期間付款失敗時，內容相同，因此直接取消', async () => {
  const { mock } = startTicketing('admin')
  mock.paymentResult = 'failed'
  await cancelAfter(async ({ id }) => {
    mock.startPayment(buyer, id)
    await waitFor(() => expect(mock.getOrder(buyer, id).payment?.status).toBe('failed'))
  }, mock)
  expect(await screen.findByRole('heading', { name: '訂單已取消' })).toBeInTheDocument()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

test('確認前無法取得最新的狀態時不取消', async () => {
  const { mock } = startTicketing('admin')
  const { order } = await cancelAfter(
    () => server.use(http.get(api('/orders/:id'), () => HttpResponse.error(), { once: true })),
    mock,
  )
  expect(await screen.findByRole('alert')).toHaveTextContent('無法連線到系統')
  expect(mock.getOrder(buyer, order.id).status).toBe('pending_payment')
})

test.each([
  ['succeeded', '已付款', '代為取消並退款'],
  ['failed', '付款失敗，等待購買人重試', '代為取消'],
] as const)('確認因付款處理中而結束後，付款結果為 %s 時不會自動再次出現', async (result, title, button) => {
  const { mock } = startTicketing('admin')
  mock.paymentDelayMs = 1200
  mock.paymentResult = result
  const order = placeOrder(mock)
  const { user } = renderApp(`/orders/${order.id}`)
  const ask = await screen.findByRole('button', { name: '代為取消' })
  mock.startPayment(buyer, order.id)
  await user.click(ask)
  expect(await screen.findByRole('heading', { name: '付款處理中' })).toBeInTheDocument()
  expect(await screen.findByRole('heading', { name: title }, { timeout: 4000 })).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '確定取消' })).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: button })).toBeEnabled()
})

/** 開啟確認，並等待最新的狀態送達。 */
async function openConfirmation(order: Order) {
  const requests = recordRequests(`/orders/${order.id}`)
  const app = renderApp(`/orders/${order.id}`)
  await app.user.click(await screen.findByRole('button', { name: '代為取消' }))
  await waitFor(() => expect(requests).toHaveLength(2))
  await waitFor(() => expect(screen.getByRole('button', { name: '確定取消' })).toBeEnabled())
  return app
}

/** 開啟確認後，在按下「確定取消」之前改變訂單。 */
async function cancelAfter(
  change: (order: Order) => unknown,
  mock = startTicketing('admin').mock,
) {
  const order = placeOrder(mock)
  const { user } = await openConfirmation(order)
  await change(order)
  await user.click(screen.getByRole('button', { name: '確定取消' }))
  return { mock, order, user }
}

test('確認時購買人剛開始付款，說明沒有取消並更新畫面', async () => {
  const { mock } = startTicketing('admin')
  mock.paymentDelayMs = 800
  const { order } = await cancelAfter(({ id }) => mock.startPayment(buyer, id), mock)
  expect(await screen.findByRole('alert')).toHaveTextContent(
    '這次沒有取消訂單購買人剛才開始付款，等待付款結果期間無法取消。畫面已更新為最新狀態。',
  )
  expect(screen.getByRole('heading', { name: '付款處理中' })).toBeInTheDocument()
  // 付款完成後說明仍然成立，避免誤以為已經取消
  expect(await screen.findByRole('heading', { name: '已付款' })).toBeInTheDocument()
  expect(screen.getByRole('alert')).toHaveTextContent('這次沒有取消訂單')
  expect(screen.getByRole('button', { name: '代為取消並退款' })).toBeEnabled()
  expect(mock.getOrder(buyer, order.id).status).toBe('paid')

  // 隨後已被取消時，說明不再適用
  mock.cancelOrder(buyer, order.id)
  returnToTab()
  expect(await screen.findByRole('heading', { name: /^訂單已取消/ })).toBeInTheDocument()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

const expireOrder = (order: Order) =>
  server.use(
    http.get(api('/orders/:id'), () =>
      HttpResponse.json({ ...order, status: 'expired', server_time: fromNow(0) }),
    ),
  )

test.each([
  ['送出前', expireOrder],
  [
    '送出後',
    (order: Order) =>
      server.use(
        http.post(api('/orders/:id/cancel'), () => {
          expireOrder(order)
          return errorResponse(409, 'order_expired')
        }),
      ),
  ],
])('%s訂單已逾時，說明不需要取消並更新畫面', async (_, change) => {
  await cancelAfter(change)
  expect(await screen.findByRole('heading', { name: '訂單已逾時' })).toBeInTheDocument()
  expect(screen.getByRole('alert')).toHaveTextContent('訂單的保留時間剛才已到，不需要取消。')
})

test('送出後才得知購買人剛開始付款時，同樣說明原因', async () => {
  const { mock } = startTicketing('admin')
  mock.paymentDelayMs = 60_000
  await cancelAfter(
    ({ id }) =>
      server.use(
        http.post(api('/orders/:id/cancel'), () => {
          mock.startPayment(buyer, id)
          return undefined
        }),
      ),
    mock,
  )
  expect(await screen.findByRole('alert')).toHaveTextContent('購買人剛才開始付款')
  expect(screen.getByRole('heading', { name: '付款處理中' })).toBeInTheDocument()
})

test('確認時購買人已自行取消，直接顯示已取消', async () => {
  const { mock } = startTicketing('admin')
  await cancelAfter(({ id }) => mock.cancelOrder(buyer, id), mock)
  expect(await screen.findByRole('heading', { name: '訂單已取消' })).toBeInTheDocument()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

test('取消沒有送達時說明無法連線，並可再試一次', async () => {
  await cancelAfter(() =>
    server.use(http.post(api('/orders/:id/cancel'), () => HttpResponse.error(), { once: true })),
  )
  expect(await screen.findByRole('alert')).toHaveTextContent('無法連線到系統')
  expect(screen.getByRole('button', { name: '代為取消' })).toBeEnabled()
})

test('取消已完成但沒有收到回應時，顯示已取消，不顯示錯誤', async () => {
  const { mock } = startTicketing('admin')
  await cancelAfter(({ id }) => {
    server.use(
      http.post(api('/orders/:id/cancel'), () => {
        mock.cancelOrder(admin, id)
        return HttpResponse.error()
      }),
    )
  }, mock)
  expect(await screen.findByRole('heading', { name: '訂單已取消' })).toBeInTheDocument()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

test.each([
  [500, 'internal_error', '系統發生錯誤'],
  [503, 'service_unavailable', '系統暫時無法使用'],
  // 期間被其他 Admin 降級時，後端視為找不到此訂單
  [404, 'not_found', '內容不存在，或你沒有查看的權限'],
  // 後端不會對 Admin 回覆，不可顯示給購買人的說明
  [409, 'cancellation_not_allowed', '系統發生錯誤'],
])('代為取消得到 %i %s 時說明原因', async (status, code, text) => {
  await cancelAfter(() =>
    server.use(http.post(api('/orders/:id/cancel'), () => errorResponse(status, code))),
  )
  const alert = await screen.findByText(new RegExp(text))
  expect(alert).toBeInTheDocument()
  expect(screen.queryByText(/代為處理/)).not.toBeInTheDocument()
})
