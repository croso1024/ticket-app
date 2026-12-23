import { screen, waitFor, within } from '@testing-library/react'
import { http } from 'msw'
import { expect, test, vi } from 'vitest'

import { MOCK_USERS } from '@/mocks/auth'
import { api, errorResponse } from '@/mocks/http'
import { startAdmin } from '@/test/admin'
import { renderApp } from '@/test/renderApp'
import { server } from '@/test/server'

const emails = () =>
  screen
    .queryAllByRole('row')
    .slice(1)
    .map((row) => within(row).queryAllByRole('cell')[0]?.textContent)
const findRow = async (email: string) => {
  const row = (await screen.findByText(email, { selector: 'td' })).closest('tr')
  if (row === null) throw new Error('找不到該列')
  return row
}

async function openEdit(user: ReturnType<typeof renderApp>['user'], email: string) {
  await user.click(await screen.findByRole('button', { name: `修改 ${email}` }))
  return within(await screen.findByRole('dialog'))
}

/** 記錄修改時送出的內容。 */
function recordChanges() {
  const sent: unknown[] = []
  server.events.on('request:start', async ({ request }) => {
    if (request.method === 'PATCH') sent.push(await request.clone().json())
  })
  return sent
}

test('列出使用者，自己的帳號不可修改', async () => {
  const { mock } = startAdmin()
  mock.users.push({ id: 9, email: 'off@example.com', role: 'viewer', is_active: false, created_at: '2020-12-24T00:00:00Z' })
  renderApp('/admin/users')
  expect(await findRow('off@example.com')).toHaveTextContent('Viewer已停用2020/12/24')
  expect(emails()).toEqual(['admin@example.com', 'user@example.com', 'viewer@example.com', 'off@example.com'])
  const self = await findRow('admin@example.com')
  expect(self).toHaveTextContent('Admin啟用中')
  expect(self).toHaveTextContent('目前的帳號')
  expect(within(self).queryByRole('button')).not.toBeInTheDocument()
})

test('篩選條件存放在網址，無法辨識的值視為沒有篩選', async () => {
  startAdmin()
  const { user, currentPath } = renderApp('/admin/users?role=viewer&is_active=true')
  await waitFor(() => expect(emails()).toEqual(['viewer@example.com']))
  await user.type(screen.getByRole('searchbox', { name: '搜尋 email' }), 'USER@{Enter}')
  expect(await screen.findByText('沒有符合條件的使用者')).toBeInTheDocument()
  expect(screen.getByRole('searchbox', { name: '搜尋 email' })).toHaveFocus()
  expect(currentPath()).toBe('/admin/users?role=viewer&is_active=true&q=USER%40')
})

test('網址的篩選條件無法辨識時忽略', async () => {
  startAdmin()
  renderApp('/admin/users?role=owner&is_active=maybe')
  await findRow('viewer@example.com')
  expect(emails()).toHaveLength(3)
})

test('載入更多', async () => {
  const { mock } = startAdmin()
  for (let id = 10; id < 32; id++) {
    mock.users.push({ id, email: `u${id}@example.com`, role: 'user', is_active: true, created_at: '2020-12-24T00:00:00Z' })
  }
  const { user } = renderApp('/admin/users')
  await waitFor(() => expect(emails()).toHaveLength(20))
  await user.click(screen.getByRole('button', { name: '載入更多' }))
  await waitFor(() => expect(emails()).toHaveLength(25))
  expect(screen.queryByRole('button', { name: '載入更多' })).not.toBeInTheDocument()
})

test('修改角色時只送出改變的欄位，並說明影響', async () => {
  startAdmin()
  const sent = recordChanges()
  const { user } = renderApp('/admin/users')
  const dialog = await openEdit(user, 'user@example.com')
  expect(dialog.getByRole('button', { name: '儲存' })).toBeDisabled()
  await user.click(dialog.getByRole('radio', { name: /^Viewer/ }))
  expect(dialog.getByRole('alert')).toHaveTextContent('此使用者會立即登出')
  await user.click(dialog.getByRole('button', { name: '儲存' }))
  await waitFor(async () => expect(await findRow('user@example.com')).toHaveTextContent('Viewer'))
  expect(sent).toEqual([{ role: 'viewer' }])
  expect(await screen.findByText('已更新 user@example.com')).toBeInTheDocument()
  server.events.removeAllListeners()
})

test('改回原本的值時沒有變更可儲存', async () => {
  startAdmin()
  const { user } = renderApp('/admin/users')
  const dialog = await openEdit(user, 'user@example.com')
  await user.click(dialog.getByRole('radio', { name: '停用' }))
  await user.click(dialog.getByRole('radio', { name: '啟用' }))
  expect(dialog.getByRole('button', { name: '儲存' })).toBeDisabled()
  expect(dialog.queryByRole('alert')).not.toBeInTheDocument()
})

test('停用帳號時，按鈕明確寫出動作', async () => {
  startAdmin()
  const sent = recordChanges()
  const { user } = renderApp('/admin/users')
  const dialog = await openEdit(user, 'viewer@example.com')
  await user.click(dialog.getByRole('radio', { name: '停用' }))
  expect(dialog.getByRole('alert')).toHaveTextContent('無法再登入')
  await user.click(dialog.getByRole('button', { name: '停用帳號' }))
  await waitFor(async () => expect(await findRow('viewer@example.com')).toHaveTextContent('已停用'))
  expect(sent).toEqual([{ is_active: false }])
  server.events.removeAllListeners()
})

test('重新啟用帳號時，不提醒會立即登出', async () => {
  const { mock } = startAdmin()
  Object.assign(mock.users[1] ?? {}, { is_active: false })
  const { user } = renderApp('/admin/users')
  const dialog = await openEdit(user, 'user@example.com')
  await user.click(dialog.getByRole('radio', { name: '啟用' }))
  expect(dialog.getByRole('button', { name: '儲存' })).toBeEnabled()
  expect(dialog.queryByRole('alert')).not.toBeInTheDocument()
})

test('修改失敗時保留視窗並說明原因，列表更新為最新的內容', async () => {
  const { mock } = startAdmin()
  server.use(
    http.patch(api('/admin/users/:id'), () => {
      // 沒有收到成功的回應，但其實已經修改
      Object.assign(mock.users[1] ?? {}, { is_active: false })
      return errorResponse(503, 'service_unavailable')
    }),
  )
  const { user } = renderApp('/admin/users')
  const dialog = await openEdit(user, 'user@example.com')
  await user.click(dialog.getByRole('radio', { name: '停用' }))
  await user.click(dialog.getByRole('button', { name: '停用帳號' }))
  expect(await dialog.findByText('系統暫時無法使用')).toBeInTheDocument()
  await waitFor(async () => expect(await findRow('user@example.com')).toHaveTextContent('已停用'))
})

test('操作者已被其他 Admin 降級時，離開管理頁', async () => {
  const { auth } = startAdmin()
  const { user } = renderApp('/admin/users')
  const dialog = await openEdit(user, 'user@example.com')
  await user.click(dialog.getByRole('radio', { name: '停用' }))
  auth.current = { ...MOCK_USERS.admin, role: 'user' }
  await user.click(dialog.getByRole('button', { name: '停用帳號' }))
  await waitFor(() => expect(screen.queryByRole('table')).not.toBeInTheDocument())
  expect(screen.getByRole('main')).toHaveTextContent('沒有權限執行此操作')
  expect(screen.queryByRole('link', { name: '使用者' })).not.toBeInTheDocument()
})

test.each(['/admin/users', '/admin/logs?request_id=abc'])('%s 只開放 Admin', async (path) => {
  startAdmin('user')
  const requested = vi.fn()
  server.events.on('request:start', ({ request }) => requested(new URL(request.url).pathname))
  renderApp(path)
  expect(await screen.findByRole('alert')).toHaveTextContent('沒有權限')
  expect(screen.queryByRole('link', { name: '日誌查詢' })).not.toBeInTheDocument()
  expect(requested.mock.calls.flat()).toEqual(['/api/v1/auth/me'])
  server.events.removeAllListeners()
})
