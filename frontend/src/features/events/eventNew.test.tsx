import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import type userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { expect, test } from 'vitest'

import { MOCK_USERS } from '@/mocks/auth'
import { api, errorResponse } from '@/mocks/http'
import { renderApp } from '@/test/renderApp'
import { recordRequests } from '@/test/requests'
import { server } from '@/test/server'
import { startTicketing } from '@/test/ticketing'

type User = ReturnType<typeof userEvent.setup>

const field = (name: string) => screen.getByRole('textbox', { name })
const local = (...args: [number, number, number, number, number]) => new Date(...args).toISOString()
const submit = (user: User) => user.click(screen.getByRole('button', { name: '建立活動' }))

async function openForm() {
  const app = renderApp('/events/new')
  await screen.findByRole('heading', { name: '建立活動' })
  return app
}

/** 選單以 `keyCode` 判斷按鍵，但 user-event 送出的一律為 0，因此按鍵沒有作用。 */
const KEY_CODES = { Tab: 9, Enter: 13, ArrowDown: 40 }
const press = (input: HTMLElement, key: keyof typeof KEY_CODES) =>
  fireEvent.keyDown(input, { key, keyCode: KEY_CODES[key] })

/** 一次輸入全部的內容。逐字輸入會重新繪製整個表單數十次，CPU 滿載時可能超過測試的時間上限。 */
async function paste(user: User, input: HTMLElement, text: string) {
  await user.click(input)
  await user.paste(text)
}

async function pickTime(user: User, name: string, text: string) {
  await user.clear(field(name))
  await paste(user, field(name), text)
  await user.keyboard('{Enter}')
}

async function fill(user: User) {
  await paste(user, field('標題'), ' 新年爵士夜 ')
  await paste(user, screen.getByRole('combobox', { name: '分類' }), '講座')
  await paste(user, field('場地'), '範例音樂廳')
  await pickTime(user, '開賣時間', '2040-01-05 12:00')
  await pickTime(user, '售票結束時間', '2040-01-20 18:30')
  await paste(user, field('第 1 個區域的代碼'), 'A')
  await paste(user, screen.getByRole('spinbutton', { name: '第 1 個區域的票價' }), '2800')
}

test('建立草稿後進入管理頁，返回時不會回到表單', async () => {
  startTicketing()
  const sent = recordRequests('POST')
  const { user, currentPath, router } = renderApp('/events')
  await user.click(await screen.findByRole('button', { name: '建立活動' }))
  await screen.findByRole('heading', { name: '建立活動' })
  await fill(user)
  await user.click(screen.getByRole('button', { name: '新增區域' }))
  await user.type(field('第 2 個區域的代碼'), 'B')
  await user.type(screen.getByRole('spinbutton', { name: '第 2 個區域的票價' }), '0')
  await submit(user)

  expect(await screen.findByText('管理活動，活動編號 2')).toBeInTheDocument()
  expect(currentPath()).toBe('/events/2/manage')
  expect(sent).toEqual([
    {
      path: '/events',
      body: {
        title: '新年爵士夜',
        description: '',
        category: '講座',
        venue: '範例音樂廳',
        // 以瀏覽器的時區輸入，送出為 UTC
        sale_starts_at: local(2040, 0, 5, 12, 0),
        sale_ends_at: local(2040, 0, 20, 18, 30),
        zones: [
          { zone_code: 'A', price: 2800 },
          { zone_code: 'B', price: 0 },
        ],
      },
    },
  ])
  await router.navigate(-1)
  await waitFor(() => expect(currentPath()).toBe('/events'))
})

test('送出前檢查欄位，說明顯示在各欄位之下', async () => {
  startTicketing()
  const sent = recordRequests('POST')
  const { user } = await openForm()
  await submit(user)
  expect(screen.getByText('有欄位需要修正')).toBeInTheDocument()
  expect(field('標題')).toHaveAccessibleDescription('請輸入標題')
  expect(screen.getByRole('combobox', { name: '分類' })).toHaveAccessibleDescription('請輸入分類')
  expect(field('開賣時間')).toHaveAccessibleDescription('請選擇開賣時間')
  const price = screen.getByRole('spinbutton', { name: '第 1 個區域的票價' })
  expect(price).toHaveAccessibleDescription('請輸入 0～10,000,000 的整數')

  await fill(user)
  // 全部修正後不再顯示提示
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  await user.clear(price)
  await user.type(price, '10000001')
  await pickTime(user, '售票結束時間', '2040-01-05 12:00')
  await user.click(screen.getByRole('button', { name: '新增區域' }))
  await user.type(field('第 2 個區域的代碼'), 'A ')
  await submit(user)
  expect(price).toHaveAccessibleDescription('請輸入 0～10,000,000 的整數')
  expect(field('售票結束時間')).toHaveAccessibleDescription('必須晚於開賣時間')
  expect(field('第 1 個區域的代碼')).not.toHaveAccessibleDescription()
  expect(field('第 2 個區域的代碼')).toHaveAccessibleDescription('區域代碼不可重複')
  expect(sent).toEqual([])
})

test('後端的欄位錯誤對應到送出時的區域，沒有對應欄位的也會顯示', async () => {
  startTicketing()
  server.use(
    http.post(api('/events'), () =>
      errorResponse(422, 'validation_failed', {
        fields: [
          { field: 'title', message: '不可包含控制字元' },
          { field: 'zones.1.price', message: '必須是整數' },
          { field: 'zones', message: '最多 100 項' },
          { field: 'body', message: 'JSON 格式錯誤' },
          { field: 'sponsor', message: '沒有這個欄位' },
        ],
      }),
    ),
  )
  const { user } = await openForm()
  await fill(user)
  await user.click(screen.getByRole('button', { name: '新增區域' }))
  await user.type(field('第 2 個區域的代碼'), 'B')
  await user.type(screen.getByRole('spinbutton', { name: '第 2 個區域的票價' }), '900')
  await submit(user)
  await waitFor(() => expect(field('標題')).toHaveAccessibleDescription('不可包含控制字元'))
  expect(screen.getByText('最多 100 項')).toBeInTheDocument()
  expect(screen.getByText('JSON 格式錯誤')).toBeInTheDocument()
  expect(screen.getByText('sponsor：沒有這個欄位')).toBeInTheDocument()
  const second = screen.getByRole('spinbutton', { name: '第 2 個區域的票價' })
  expect(second).toHaveAccessibleDescription('必須是整數')

  // 移除前面的區域後，錯誤仍在原本的區域
  await user.click(screen.getByRole('button', { name: '移除第 1 個區域' }))
  const remaining = screen.getByRole('spinbutton', { name: '第 1 個區域的票價' })
  expect(remaining).toHaveValue('900')
  expect(remaining).toHaveAccessibleDescription('必須是整數')
})

// 必須逐字輸入，不可改用貼上：每個字輸入後都會重新繪製與轉換格式
test('可逐字輸入多個字的區域代碼與 5 位數以上的票價', async () => {
  startTicketing()
  const { user } = await openForm()
  const price = screen.getByRole('spinbutton', { name: '第 1 個區域的票價' })
  await user.type(field('第 1 個區域的代碼'), 'VIP')
  await user.type(price, '1280000')
  expect(field('第 1 個區域的代碼')).toHaveValue('VIP')
  expect(price).toHaveValue('1,280,000')
  await submit(user)
  expect(field('標題')).toHaveAccessibleDescription('請輸入標題')
  expect(price).not.toHaveAccessibleDescription()
})

test('票價接受全形的數字與逗號', async () => {
  startTicketing()
  const { user } = await openForm()
  const price = screen.getByRole('spinbutton', { name: '第 1 個區域的票價' })
  await paste(user, price, '２，８００')
  await submit(user)
  expect(price).toHaveValue('2,800')
  expect(price).not.toHaveAccessibleDescription()
})

test('快速連點只建立一筆', async () => {
  startTicketing()
  const sent = recordRequests('POST')
  const { user } = await openForm()
  await fill(user)
  const button = screen.getByRole('button', { name: '建立活動' })
  // 兩次都在畫面更新之前
  button.click()
  button.click()
  await screen.findByText('管理活動，活動編號 2')
  expect(sent).toHaveLength(1)
})

test.each([
  ['斷線', () => HttpResponse.error()],
  ['系統錯誤', () => errorResponse(503, 'service_unavailable')],
])('%s時不知道是否已建立，須先確認才能再次送出', async (_, respond) => {
  startTicketing()
  const sent = recordRequests('POST')
  server.use(http.post(api('/events'), respond, { once: true }))
  const { user } = await openForm()
  await fill(user)
  await submit(user)
  const notice = (await screen.findByText('無法確認活動是否已建立')).closest('[role=alert]')
  expect(notice).not.toHaveTextContent('再試一次')
  const link = within(notice as HTMLElement).getByRole('link', { name: /我的活動/ })
  expect(link).toHaveAttribute('href', '/events?mine=true')
  // 開啟新的分頁，此頁的輸入仍保留
  expect(link).toHaveAttribute('target', '_blank')
  expect(field('標題')).toHaveValue(' 新年爵士夜 ')
  expect(screen.getByRole('button', { name: '建立活動' })).toBeDisabled()

  await user.click(screen.getByRole('button', { name: '已確認沒有建立，繼續編輯' }))
  expect(sent).toHaveLength(1)
  await submit(user)
  expect(await screen.findByText('管理活動，活動編號 2')).toBeInTheDocument()
})

test('分類列出所有常用的選項，按下 Enter 不會取代自行輸入的內容', async () => {
  startTicketing()
  const { user } = await openForm()
  const category = screen.getByRole('combobox', { name: '分類' })
  await user.type(category, '講座')
  for (const name of ['演唱會', '音樂節', '舞台劇', '運動賽事', '展覽']) {
    expect(screen.getByText(name, { selector: '.ant-select-item-option-content' })).toBeInTheDocument()
  }
  press(category, 'Enter')
  expect(category).toHaveValue('講座')
  await user.click(category)
  await user.click(screen.getByText('舞台劇', { selector: '.ant-select-item-option-content' }))
  expect(category).toHaveValue('舞台劇')
})

test.each(['Enter', 'Tab'] as const)(
  '輸入的分類是常用選項的開頭時，按下 %s 仍保留輸入的內容',
  async (key) => {
    startTicketing()
    const { user } = await openForm()
    const category = screen.getByRole('combobox', { name: '分類' })
    await user.type(category, '音樂')
    await screen.findByText('音樂節', { selector: '.ant-select-item-option-content' })
    press(category, key)
    expect(category).toHaveValue('音樂')
    await waitFor(() => expect(category).toHaveAttribute('aria-expanded', 'false'))
  },
)

test('分類可用上下鍵選擇', async () => {
  startTicketing()
  const { user } = await openForm()
  const category = screen.getByRole('combobox', { name: '分類' })
  await user.type(category, '音樂')
  await screen.findByText('演唱會', { selector: '.ant-select-item-option-content' })
  // 自動選取的是「音樂節」，按下方向鍵後為下一項
  press(category, 'ArrowDown')
  press(category, 'Enter')
  expect(category).toHaveValue('舞台劇')
})

test('有輸入的內容時，離開前先確認', async () => {
  startTicketing()
  const { user, currentPath } = await openForm()
  await user.type(field('標題'), 'x')
  await user.click(screen.getByRole('link', { name: '返回活動列表' }))
  const dialog = within(await screen.findByRole('dialog'))
  await user.click(dialog.getByRole('button', { name: '繼續編輯' }))
  expect(currentPath()).toBe('/events/new')
  expect(field('標題')).toHaveValue('x')
  await user.click(screen.getByRole('button', { name: '取消' }))
  await user.click(await screen.findByRole('button', { name: '捨棄並離開' }))
  await waitFor(() => expect(currentPath()).toBe('/events'))
})

test('沒有輸入時直接離開', async () => {
  startTicketing()
  const { user, currentPath } = await openForm()
  await user.click(screen.getByRole('button', { name: '取消' }))
  await waitFor(() => expect(currentPath()).toBe('/events'))
})

test('Viewer 不可建立活動，也不送出請求', async () => {
  startTicketing('viewer')
  const sent = recordRequests('GET')
  renderApp('/events/new')
  expect(await screen.findByRole('alert')).toHaveTextContent('沒有權限')
  expect(sent.map(({ path }) => path)).toEqual(['/auth/me'])
})

test('建立時剛被改為 Viewer，改為顯示沒有權限', async () => {
  const { auth } = startTicketing()
  const { user } = await openForm()
  await fill(user)
  auth.current = { ...MOCK_USERS.user, role: 'viewer' }
  await submit(user)
  await waitFor(() => expect(screen.queryByRole('button', { name: '建立活動' })).not.toBeInTheDocument())
  expect(screen.getByRole('main')).toHaveTextContent('沒有權限執行此操作')
})
