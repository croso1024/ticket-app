import { screen, waitFor, within } from '@testing-library/react'
import { http } from 'msw'
import { expect, test } from 'vitest'

import { api, errorResponse } from '@/mocks/http'
import { logEntry, startAdmin } from '@/test/admin'
import { renderApp } from '@/test/renderApp'
import { server } from '@/test/server'

const rows = () => screen.queryAllByRole('row').slice(1)
const search = async (user: ReturnType<typeof renderApp>['user'], text: string) => {
  const input = await screen.findByRole('searchbox', { name: '請求編號' })
  await user.clear(input)
  await user.type(input, `${text}{Enter}`)
}

test('以請求編號查詢，並可由金流回呼前往另一個請求', async () => {
  const { mock } = startAdmin()
  mock.logs.push(
    logEntry({ payload: { path: '/api/v1/orders', status_code: 201 } }),
    logEntry({ service: 'payment', event: 'payment_accepted', level: 'warning' }),
    logEntry({ request_id: 'callback-9', parent_request_id: 'abc-123', event: 'payment_succeeded' }),
    logEntry({ request_id: 'callback-9', event: 'only_in_callback' }),
    logEntry({ request_id: 'other', event: 'unrelated' }),
  )
  const { user, currentPath } = renderApp('/admin/logs')
  // 前後的空白通常來自複製貼上
  await search(user, ' abc-123 ')
  await waitFor(() => expect(rows()).toHaveLength(3))
  expect(currentPath()).toBe('/admin/logs?request_id=abc-123')
  expect(rows()[0]).toHaveTextContent('2020/12/24 12:00:05.007APIinfohttp_request')
  expect(rows()[0]).toHaveTextContent('{"path":"/api/v1/orders","status_code":201}')
  expect(rows()[1]).toHaveTextContent('金流服務warningpayment_accepted')

  await user.click(screen.getByRole('link', { name: 'callback-9' }))
  expect(await screen.findByText('only_in_callback')).toBeInTheDocument()
  expect(screen.getByRole('searchbox', { name: '請求編號' })).toHaveValue('callback-9')
  // 由回呼也能回到引發它的請求
  expect(screen.getByRole('link', { name: 'abc-123' })).toBeInTheDocument()
})

test('traceback 保留換行，與其他欄位分開顯示', async () => {
  const { mock } = startAdmin()
  mock.logs.push(logEntry({ level: 'error', payload: { traceback: 'File "a.py"\nValueError', path: '/x' } }))
  renderApp('/admin/logs?request_id=abc-123')
  const [row] = await waitFor(() => {
    expect(rows()).toHaveLength(1)
    return rows() as [HTMLElement]
  })
  expect(within(row).getByText('traceback').closest('details')?.textContent).toBe(
    'tracebackFile "a.py"\nValueError',
  )
  expect(within(row).getByText('{"path":"/x"}')).toBeInTheDocument()
})

test('查無日誌時，以相同的編號可再查詢一次', async () => {
  const { mock } = startAdmin()
  const { user } = renderApp('/admin/logs?request_id=abc-123')
  expect(await screen.findByText(/查無日誌/)).toBeInTheDocument()
  mock.logs.push(logEntry({ event: 'written_later' }))
  await user.click(screen.getByRole('button', { name: '查詢' }))
  expect(await screen.findByText('written_later')).toBeInTheDocument()
})

test('載入更多', async () => {
  const { mock } = startAdmin()
  mock.logs.push(...Array.from({ length: 101 }, (_, i) => logEntry({ event: `event_${i}` })))
  const { user } = renderApp('/admin/logs?request_id=abc-123')
  await waitFor(() => expect(rows()).toHaveLength(100))
  await user.click(screen.getByRole('button', { name: '載入更多' }))
  await waitFor(() => expect(rows()).toHaveLength(101))
})

test('格式不正確與查詢失敗時說明原因', async () => {
  startAdmin()
  const { user } = renderApp('/admin/logs')
  await search(user, '編號')
  expect(await screen.findByRole('alert')).toHaveTextContent('格式不正確')
  // 可直接以鍵盤修正
  expect(screen.getByRole('searchbox', { name: '請求編號' })).toHaveFocus()
  server.use(http.get(api('/admin/logs'), () => errorResponse(403, 'something_new')))
  await search(user, 'abc-123')
  await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('系統發生錯誤'))
})

test('沒有輸入編號時不查詢', async () => {
  startAdmin()
  const { user, currentPath } = renderApp('/admin/logs')
  await user.click(await screen.findByRole('button', { name: '查詢' }))
  expect(currentPath()).toBe('/admin/logs')
  expect(screen.queryByRole('table')).not.toBeInTheDocument()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})
