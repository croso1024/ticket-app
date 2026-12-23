import { onlineManager } from '@tanstack/react-query'
import { act, screen, waitFor } from '@testing-library/react'
import { delay, http, HttpResponse } from 'msw'
import { expect, test } from 'vitest'

import { MOCK_USERS } from '@/mocks/auth'
import { api, errorResponse } from '@/mocks/http'
import { renderApp } from '@/test/renderApp'
import { server } from '@/test/server'
import { fromNow, placeOrder, startTicketing } from '@/test/ticketing'

import { orderQuery } from './queries'

const payButton = () => screen.findByRole('button', { name: /付款 NT\$10,080/ })

/** 確認按鈕短暫延遲後才可按下。 */
async function confirmCancel(user: ReturnType<typeof renderApp>['user']) {
  await waitFor(() => expect(screen.getByRole('button', { name: '確定取消' })).toBeEnabled())
  await user.click(screen.getByRole('button', { name: '確定取消' }))
}

test('付款成功後自動更新，再取消並等待退款完成', async () => {
  const { mock } = startTicketing()
  const { user } = renderApp(`/orders/${placeOrder(mock).id}`)
  await user.click(await payButton())
  expect(await screen.findByText('付款處理中')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '取消訂單' })).not.toBeInTheDocument()

  await user.click(await screen.findByRole('button', { name: '取消並退款' }))
  expect(screen.getByText('將退款 NT$10,080，座位會立即釋出。要取消嗎？')).toBeInTheDocument()
  await confirmCancel(user)
  expect(await screen.findByText('訂單已取消，退款處理中')).toBeInTheDocument()
  // 退款中每 5 秒查詢一次
  expect(await screen.findByText('訂單已取消，已全額退款', {}, { timeout: 7000 })).toBeInTheDocument()
})

test('付款失敗後可再試一次', async () => {
  const { mock } = startTicketing()
  mock.paymentResult = 'failed'
  const { user } = renderApp(`/orders/${placeOrder(mock).id}`)
  await user.click(await payButton())
  expect(await screen.findByText('付款失敗，可再試一次')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: '重新付款 NT$10,080' })).toBeEnabled()
})

test('取消前須再次確認，可選擇保留', async () => {
  const { mock } = startTicketing()
  const order = placeOrder(mock)
  const { user } = renderApp(`/orders/${order.id}`)
  await user.click(await screen.findByRole('button', { name: '取消訂單' }))
  await user.click(screen.getByRole('button', { name: '保留訂單' }))
  expect(mock.getOrder(MOCK_USERS.user, order.id).status).toBe('pending_payment')
  await user.click(screen.getByRole('button', { name: '取消訂單' }))
  await confirmCancel(user)
  expect(await screen.findByRole('heading', { name: '訂單已取消' })).toBeInTheDocument()
  expect(screen.getByRole('link', { name: '重新選位' })).toHaveAttribute('href', '/events/1')
})

test('取消之前送出的查詢較晚回應時，不會覆蓋取消的結果', async () => {
  const { mock } = startTicketing()
  const { id } = placeOrder(mock)
  const { user, queryClient } = renderApp(`/orders/${id}`)
  await user.click(await screen.findByRole('button', { name: '取消訂單' }))
  const { queryKey } = orderQuery(id)
  const pending = queryClient.getQueryData(queryKey)
  let respond: () => void = () => undefined
  let isSent = false
  const isReleased = new Promise<void>((done) => (respond = done))
  server.use(
    http.get(
      api('/orders/:id'),
      async () => {
        isSent = true
        await isReleased
        return HttpResponse.json(pending)
      },
      { once: true },
    ),
  )
  act(() => void queryClient.invalidateQueries({ queryKey }))
  await waitFor(() => expect(isSent).toBe(true))
  await confirmCancel(user)
  await screen.findByRole('heading', { name: '訂單已取消' })
  await act(async () => {
    respond()
    await delay(200)
  })
  expect(screen.getByRole('heading', { name: '訂單已取消' })).toBeInTheDocument()
})

test('倒數歸零後顯示確認中，由後端回覆是否逾時', async () => {
  const { mock } = startTicketing()
  mock.holdSeconds = 1
  const order = placeOrder(mock)
  let status = 'pending_payment'
  server.use(
    http.get(api('/orders/:id'), () =>
      HttpResponse.json({ ...order, status, server_time: new Date().toISOString() }),
    ),
  )
  renderApp(`/orders/${order.id}`)
  expect(await screen.findByText('保留時間已到')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: '確認中' })).toBeDisabled()
  expect(screen.queryByRole('button', { name: /付款/ })).not.toBeInTheDocument()
  status = 'expired'
  expect(await screen.findByRole('heading', { name: '訂單已逾時' })).toBeInTheDocument()
})

test('付款時訂單已逾時，依最新的狀態顯示，不說明是否扣款', async () => {
  const { mock } = startTicketing()
  const order = placeOrder(mock)
  const { user } = renderApp(`/orders/${order.id}`)
  const button = await payButton()
  // 在另一個分頁付款，且訂單在付款結果確認前逾時
  const expired = { ...order, status: 'expired', payment: { id: 1, status: 'processing' } }
  server.use(
    http.post(api('/orders/:id/payments'), () => errorResponse(409, 'order_expired')),
    http.get(api('/orders/:id'), () => HttpResponse.json(expired)),
  )
  await user.click(button)
  expect(await screen.findByText('訂單已逾時，正在確認付款結果')).toBeInTheDocument()
  expect(screen.queryByText(/沒有扣款/)).not.toBeInTheDocument()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

test('付款沒有收到回應時，先重新取得訂單，不自動重送', async () => {
  const { mock } = startTicketing()
  const order = placeOrder(mock)
  let payments = 0
  server.use(
    http.post(api('/orders/:id/payments'), () => {
      payments += 1
      mock.startPayment(MOCK_USERS.user, order.id)
      return HttpResponse.error()
    }),
  )
  mock.paymentDelayMs = 1000
  const { user } = renderApp(`/orders/${order.id}`)
  await user.click(await payButton())
  expect(await screen.findByText('付款處理中')).toBeInTheDocument()
  // 已得知付款正在處理，不可再顯示無法連線
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  expect(await screen.findByText('購票完成')).toBeInTheDocument()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  expect(payments).toBe(1)
})

test('付款沒有送達時，說明無法連線並可再試一次', async () => {
  const { mock } = startTicketing()
  server.use(http.post(api('/orders/:id/payments'), () => HttpResponse.error()))
  const { user } = renderApp(`/orders/${placeOrder(mock).id}`)
  await user.click(await payButton())
  expect(await screen.findByRole('alert')).toHaveTextContent('無法連線到系統')
  expect(await payButton()).toBeEnabled()
})

test('已在另一個分頁付款，之後付款失敗時，不留下過期的說明', async () => {
  const { mock } = startTicketing()
  mock.paymentResult = 'failed'
  mock.paymentDelayMs = 300
  const order = placeOrder(mock)
  const { user } = renderApp(`/orders/${order.id}`)
  const button = await payButton()
  mock.startPayment(MOCK_USERS.user, order.id)
  await user.click(button)
  expect(await screen.findByText('付款失敗，可再試一次')).toBeInTheDocument()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

test('離線時立即說明無法連線，恢復後不會自動付款', async () => {
  const { mock } = startTicketing()
  let payments = 0
  server.use(
    http.post(api('/orders/:id/payments'), () => {
      payments += 1
      return HttpResponse.error()
    }),
  )
  const { user } = renderApp(`/orders/${placeOrder(mock).id}`)
  const button = await payButton()
  onlineManager.setOnline(false)
  await user.click(button)
  expect(await screen.findByRole('alert')).toHaveTextContent('無法連線到系統')
  onlineManager.setOnline(true)
  expect(payments).toBe(1)
})

test('電腦的時鐘不準時，倒數以伺服器時間計算', async () => {
  const { mock } = startTicketing()
  const order = placeOrder(mock)
  // 伺服器比這台電腦快 1 小時，保留時間剩餘 100 秒
  server.use(
    http.get(api('/orders/:id'), () =>
      HttpResponse.json({ ...order, hold_expires_at: fromNow(3700), server_time: fromNow(3600) }),
    ),
  )
  renderApp(`/orders/${order.id}`)
  expect(await screen.findByRole('timer')).toHaveTextContent(/^01:(40|39)$/)
})

test('訂單在其他地方被取消時，說明目前的狀態', async () => {
  const { mock } = startTicketing()
  const order = placeOrder(mock)
  const { user } = renderApp(`/orders/${order.id}`)
  const button = await payButton()
  mock.cancelOrder(MOCK_USERS.user, order.id)
  await user.click(button)
  expect(await screen.findByText(/這筆訂單已經取消/)).toBeInTheDocument()
  expect(screen.getByRole('heading', { name: '訂單已取消' })).toBeInTheDocument()
})

test('售票提前結束後，無法自行取消已付款的訂單', async () => {
  const { mock } = startTicketing()
  const order = placeOrder(mock)
  mock.startPayment(MOCK_USERS.user, order.id)
  await waitFor(() => expect(mock.getOrder(MOCK_USERS.user, order.id).status).toBe('paid'))
  server.use(http.post(api('/orders/:id/cancel'), () => errorResponse(409, 'cancellation_not_allowed')))
  const { user } = renderApp(`/orders/${order.id}`)
  await user.click(await screen.findByRole('button', { name: '取消並退款' }))
  await confirmCancel(user)
  expect(await screen.findByText('售票已結束，無法自行取消')).toBeInTheDocument()
})

test('我的訂單由新到舊，並可載入更多', async () => {
  const { mock } = startTicketing()
  // 已取消的訂單不占用額度，因此可建立很多筆
  for (let i = 0; i < 24; i++) mock.cancelOrder(MOCK_USERS.user, placeOrder(mock, 1).id)
  const latest = placeOrder(mock, 1)
  const { user } = renderApp('/orders')
  const links = () => screen.getAllByRole('link', { name: /訂單 \d+/ })
  await waitFor(() => expect(links()).toHaveLength(20))
  expect(links()[0]).toHaveAttribute('href', `/orders/${latest.id}`)
  expect(links()[0]).toHaveTextContent('等待付款')
  await user.click(screen.getByRole('button', { name: '載入更多' }))
  await waitFor(() => expect(links()).toHaveLength(25))
  expect(screen.queryByRole('button', { name: '載入更多' })).not.toBeInTheDocument()
})

test('沒有訂單時提供前往活動的連結', async () => {
  startTicketing()
  renderApp('/orders')
  expect(await screen.findByText('還沒有訂單')).toBeInTheDocument()
})

test('連點兩下取消按鈕，不會略過確認', async () => {
  const { mock } = startTicketing()
  const order = placeOrder(mock)
  const { user } = renderApp(`/orders/${order.id}`)
  await user.click(await screen.findByRole('button', { name: '取消訂單' }))
  await user.click(screen.getByRole('button', { name: '確定取消' }))
  expect(screen.getByText('取消後座位會立即釋出，要取消嗎？')).toBeInTheDocument()
  expect(mock.getOrder(MOCK_USERS.user, order.id).status).toBe('pending_payment')
})

test('快速連點付款時只送出一次', async () => {
  const { mock } = startTicketing()
  let payments = 0
  server.events.on('request:start', ({ request }) => {
    if (request.url.endsWith('/payments')) payments += 1
  })
  renderApp(`/orders/${placeOrder(mock).id}`)
  const button = await payButton()
  // 在同一次更新內點選兩次，按鈕還來不及停用
  act(() => {
    button.click()
    button.click()
  })
  expect(await screen.findByText('付款處理中')).toBeInTheDocument()
  expect(payments).toBe(1)
  server.events.removeAllListeners()
})

test.each(['/orders', '/orders/3001'])('Viewer 開啟 %s 時顯示沒有權限，且不送出請求', async (path) => {
  startTicketing('viewer')
  let requests = 0
  server.events.on('request:start', ({ request }) => {
    if (request.url.includes('/orders')) requests += 1
  })
  renderApp(path)
  expect(await screen.findByText('沒有權限執行此操作')).toBeInTheDocument()
  expect(requests).toBe(0)
  server.events.removeAllListeners()
})
