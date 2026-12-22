import { act, cleanup, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { beforeEach, expect, test, vi } from 'vitest'

import { AuthMock, MOCK_USERS } from '@/mocks/auth'
import { api, errorResponse } from '@/mocks/http'
import * as navigation from '@/shared/navigation'
import { renderApp } from '@/test/renderApp'
import { server } from '@/test/server'
import { placeOrder, startTicketing } from '@/test/ticketing'

import { sessionQuery } from './session'

let auth: AuthMock

beforeEach(() => {
  auth = new AuthMock()
  server.use(...auth.handlers)
})

async function submit(user: ReturnType<typeof renderApp>['user'], email: string, password: string, button = '登入') {
  await user.type(await screen.findByLabelText('Email'), email)
  await user.type(screen.getByLabelText('密碼'), password)
  await user.click(screen.getByRole('button', { name: button }))
}

test('未登入時導向登入頁，登入後回到原本的頁面', async () => {
  const { user, currentPath } = renderApp('/orders?status=paid')
  await submit(user, 'user@example.com', 'user-password')
  expect(await screen.findByText('user@example.com')).toBeInTheDocument()
  expect(currentPath()).toBe('/orders?status=paid')
})

test('帳號或密碼錯誤時留在登入頁，並保留已輸入的 email', async () => {
  const { user, currentPath } = renderApp('/login')
  await submit(user, 'user@example.com', 'wrong')
  expect(await screen.findByRole('alert')).toHaveTextContent('帳號或密碼錯誤')
  expect(currentPath()).toBe('/login')
  expect(screen.getByLabelText('Email')).toHaveValue('user@example.com')
})

test('操作期間憑證失效時導向登入頁', async () => {
  auth.current = MOCK_USERS.user
  let isExpired = false
  server.use(
    http.get(api('/orders'), () =>
      isExpired
        ? errorResponse(401, 'unauthenticated')
        : HttpResponse.json({ items: [], next_cursor: null, server_time: new Date().toISOString() }),
    ),
  )
  const { queryClient, currentPath } = renderApp('/orders')
  await screen.findByText('還沒有訂單')
  isExpired = true
  auth.current = null
  // 只有訂單的請求得到憑證失效，不直接重新確認登入狀態
  await queryClient.refetchQueries({ queryKey: ['orders'] })
  await waitFor(() => expect(currentPath()).toBe('/login?returnTo=%2Forders'))
})

test('背景重新確認時遇到系統錯誤，不會中斷目前的頁面', async () => {
  auth.current = MOCK_USERS.user
  const { queryClient, currentPath } = renderApp('/orders')
  await screen.findByText('user@example.com')
  server.use(http.get(api('/auth/me'), () => errorResponse(500, 'internal_error')))
  await queryClient.refetchQueries({ queryKey: sessionQuery.queryKey })
  expect(screen.getByText('user@example.com')).toBeInTheDocument()
  expect(currentPath()).toBe('/orders')
})

test('Viewer 看不到「我的訂單」', async () => {
  auth.current = MOCK_USERS.viewer
  renderApp('/events')
  expect(await screen.findByRole('link', { name: '活動' })).toBeInTheDocument()
  expect(screen.queryByRole('link', { name: '我的訂單' })).not.toBeInTheDocument()
})

test.each([
  ['成功', 204],
  ['憑證已經失效', 401],
])('登出%s時重新載入登入頁', async (_, status) => {
  const reloadAt = vi.spyOn(navigation, 'reloadAt').mockReturnValue()
  auth.current = MOCK_USERS.user
  const { user } = renderApp('/events')
  const button = await screen.findByRole('button', { name: '登出' })
  if (status === 401) auth.current = null
  await user.click(button)
  await waitFor(() => expect(reloadAt).toHaveBeenCalledWith('/login'))
})

test('註冊後帶著 email 前往登入頁', async () => {
  server.use(
    http.post(api('/auth/register'), () =>
      HttpResponse.json({ id: 9, email: 'new@example.com', role: 'user' }, { status: 201 }),
    ),
  )
  const { user, currentPath } = renderApp('/register')
  await submit(user, 'NEW@example.com', 'long-password', '註冊')
  expect(await screen.findByText('註冊完成')).toBeInTheDocument()
  expect(currentPath()).toBe('/login')
  expect(screen.getByLabelText('Email')).toHaveValue('new@example.com')
})

test('註冊失敗時顯示各欄位的原因', async () => {
  const fields = [{ field: 'password', message: '至少需要 8 個字元' }]
  server.use(http.post(api('/auth/register'), () => errorResponse(422, 'validation_failed', { fields })))
  const { user } = renderApp('/register')
  await submit(user, 'new@example.com', 'short', '註冊')
  expect(await screen.findByText('至少需要 8 個字元')).toBeInTheDocument()
})

test('email 已註冊時可前往登入', async () => {
  server.use(http.post(api('/auth/register'), () => errorResponse(409, 'email_already_registered')))
  const { user } = renderApp('/register')
  await submit(user, 'user@example.com', 'long-password', '註冊')
  expect(await screen.findByRole('link', { name: '前往登入' })).toHaveAttribute('href', '/login')
})

test('系統錯誤附上完整的 request_id', async () => {
  server.use(http.post(api('/auth/login'), () => errorResponse(500, 'internal_error')))
  const { user } = renderApp('/login')
  await submit(user, 'user@example.com', 'user-password')
  expect(await screen.findByText(/^編號：[0-9a-f]{32}$/)).toBeInTheDocument()
})

test('重新確認登入狀態的期間切換頁面，不會遺失結果', async () => {
  auth.current = MOCK_USERS.viewer
  const { queryClient } = renderApp('/events')
  await screen.findByText('viewer@example.com')
  const recheck = queryClient.refetchQueries({ queryKey: sessionQuery.queryKey })
  auth.current = MOCK_USERS.admin
  // 所有使用登入狀態的元件都卸載，且請求尚未完成
  cleanup()
  await recheck
  expect(queryClient.getQueryData(sessionQuery.queryKey)?.role).toBe('admin')
})

test.each([
  ['在目前的頁面', false],
  ['已被導向登入頁', true],
])('在另一個分頁切換帳號時，不留下前一位使用者的資料：%s', async (_, isLoggedOutFirst) => {
  const ticketing = startTicketing('user')
  const order = placeOrder(ticketing.mock)
  const { queryClient, currentPath } = renderApp(`/orders/${order.id}`)
  await screen.findByText('座位已鎖定，等待付款')
  const recheck = () => act(() => queryClient.refetchQueries({ queryKey: sessionQuery.queryKey }))
  if (isLoggedOutFirst) {
    ticketing.auth.current = null
    await recheck()
    await waitFor(() => expect(currentPath()).toContain('/login'))
  }
  ticketing.auth.current = { id: 99, email: 'other@example.com', role: 'user' }
  await recheck()
  expect(await screen.findByText('找不到這個頁面')).toBeInTheDocument()
  expect(screen.getByText('other@example.com')).toBeInTheDocument()
  expect(screen.queryByText(/冬日星光演唱會/)).not.toBeInTheDocument()
})
