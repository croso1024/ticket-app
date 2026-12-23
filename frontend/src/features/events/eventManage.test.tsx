import { act, screen, waitFor, within } from '@testing-library/react'
import type userEvent from '@testing-library/user-event'
import { delay, http, HttpResponse } from 'msw'
import { expect, test, vi } from 'vitest'

import { MOCK_USERS } from '@/mocks/auth'
import { api, errorResponse } from '@/mocks/http'
import { regularZone, type TicketingMock } from '@/mocks/ticketing'
import * as navigation from '@/shared/navigation'
import { renderApp } from '@/test/renderApp'
import { recordRequests } from '@/test/requests'
import { server } from '@/test/server'
import { fromNow, startTicketing } from '@/test/ticketing'

import { eventQuery } from './queries'

type User = ReturnType<typeof userEvent.setup>
type App = ReturnType<typeof renderApp>

const { admin: ADMIN, user: OWNER } = MOCK_USERS
const START = new Date(2040, 0, 5, 12, 0, 30).toISOString()
const END = new Date(2040, 0, 20, 18, 0, 45).toISOString()

/** 活動 2 為 User 的草稿，A、B 區都有座位，C 區沒有。 */
function startDraft(role: keyof typeof MOCK_USERS = 'user', fields = {}) {
  const started = startTicketing(role)
  started.mock.addEvent(
    {
      id: 2,
      title: '新年爵士夜',
      description: '第一行\n第二行',
      venue: '範例音樂廳',
      status: 'draft',
      version: 1,
      created_by: OWNER.id,
      sale_starts_at: START,
      sale_ends_at: END,
      ...fields,
    },
    [regularZone('A', 2800, 2, 5), regularZone('B', 1800, 1, 3), regularZone('C', 900, 0, 0)],
  )
  return started
}

/** 對方在另一個瀏覽器修改。 */
const editElsewhere = (mock: TicketingMock, changes: object, version: number) =>
  mock.updateEvent(ADMIN, 2, { version, ...changes })
const publishElsewhere = (mock: TicketingMock, version: number) => mock.publishEvent(ADMIN, 2, version)

const field = (name: string) => screen.getByRole('textbox', { name })
const price = (number: number) =>
  screen.getByRole('spinbutton', { name: `第 ${number} 個區域的票價` })
// jsdom 沒有動畫結束的事件，載入的圖示可能一直留在按鈕上
const button = (name: string) =>
  screen.getByRole('button', { name: (text) => text.replace(/^loading /, '') === name })

async function openManager() {
  const app = renderApp('/events/2/manage')
  await screen.findByText('管理活動，活動編號 2')
  return app
}

async function replace(user: User, input: HTMLElement, text: string) {
  await user.clear(input)
  await user.type(input, text)
}

const save = async (user: User) => {
  await waitFor(() => expect(button('儲存變更')).not.toHaveClass('ant-btn-loading'))
  await user.click(button('儲存變更'))
}
const refetch = ({ queryClient }: App) =>
  act(async () => {
    await queryClient.refetchQueries({ queryKey: eventQuery(2).queryKey })
    // 等待結果交給元件，否則「不覆蓋輸入」的檢查會在更新之前就通過
    await delay(50)
  })

async function openDialog(user: User, name: '發布活動' | '刪除活動') {
  await user.click(button(name))
  const element = await screen.findByRole('dialog')
  return { element, confirm: () => user.click(within(element).getByRole('button', { name })) }
}

// ---- 修改 ----

test('只送出有變更的欄位，儲存後以新的 version 繼續修改', async () => {
  startDraft()
  const sent = recordRequests('PATCH')
  const { user } = await openManager()
  expect(button('儲存變更')).toBeDisabled()
  expect(screen.getByText('沒有未儲存的變更')).toBeInTheDocument()

  await replace(user, field('標題'), '新年爵士夜 加演場 ')
  expect(screen.getByText('有尚未儲存的變更')).toBeInTheDocument()
  await save(user)
  expect(await screen.findByRole('heading', { name: '新年爵士夜 加演場' })).toBeInTheDocument()
  expect(screen.getByText('沒有未儲存的變更')).toBeInTheDocument()

  await replace(user, price(3), '1000')
  await save(user)
  await waitFor(() => expect(button('儲存變更')).toBeDisabled())
  expect(sent.map(({ body }) => body)).toEqual([
    { version: 1, title: '新年爵士夜 加演場' },
    {
      version: 2,
      zones: [
        { zone_code: 'A', price: 2800 },
        { zone_code: 'B', price: 1800 },
        { zone_code: 'C', price: 1000 },
      ],
    },
  ])
})

test('原有的秒數沒有顯示，沒有修改時不送出，修改後以畫面上的分鐘為準', async () => {
  startDraft()
  const sent = recordRequests('PATCH')
  const { user } = await openManager()
  expect(field('開賣時間')).toHaveValue('2040-01-05 12:00')
  // 開啟後沒有改變，或輸入相同的時間
  await user.click(field('開賣時間'))
  await user.click(field('標題'))
  await user.clear(field('售票結束時間'))
  await user.type(field('售票結束時間'), '2040-01-20 18:00{Enter}')
  expect(screen.getByText('沒有未儲存的變更')).toBeInTheDocument()

  await user.clear(field('售票結束時間'))
  await user.type(field('售票結束時間'), '2040-01-21 18:00{Enter}')
  await save(user)
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]?.body).toEqual({
    version: 1,
    sale_ends_at: new Date(2040, 0, 21, 18, 0).toISOString(),
  })
})

test('由日曆選擇日期時，不沿用沒有顯示的秒數', async () => {
  startDraft()
  const sent = recordRequests('PATCH')
  const { user } = await openManager()
  await user.click(field('售票結束時間'))
  await user.click(await screen.findByTitle('2040-01-21'))
  await user.click(field('標題'))
  expect(field('售票結束時間')).toHaveValue('2040-01-21 18:00')
  await save(user)
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]?.body).toEqual({
    version: 1,
    sale_ends_at: new Date(2040, 0, 21, 18, 0).toISOString(),
  })
})

test('票價無法解析時保留輸入並提示，不送出先前輸入的部分數字', async () => {
  startDraft()
  const sent = recordRequests('PATCH')
  const { user } = await openManager()
  await replace(user, price(1), '28o0')
  await save(user)
  expect(price(1)).toHaveValue('28o0')
  expect(price(1)).toHaveAccessibleDescription('請輸入 0～10,000,000 的整數')
  expect(sent).toEqual([])
  // 清空後不可恢復為無法解析的文字
  await user.clear(price(1))
  await user.click(field('標題'))
  expect(price(1)).toHaveValue('')

  await user.type(price(1), '2x{Backspace}900')
  expect(price(1)).toHaveValue('2,900')
  await save(user)
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]?.body).toMatchObject({ zones: [{ price: 2900 }, { price: 1800 }, { price: 900 }] })
})

test('改回原本的內容、捨棄變更時沒有變更可儲存', async () => {
  startDraft()
  const { user } = await openManager()
  await user.type(field('場地'), 'x')
  expect(button('儲存變更')).toBeEnabled()
  await user.type(field('場地'), '{Backspace}')
  expect(button('儲存變更')).toBeDisabled()

  await user.click(button('移除第 1 個區域'))
  await user.type(field('描述（選填）'), 'x')
  await user.click(button('捨棄變更'))
  expect(field('描述（選填）')).toHaveValue('第一行\n第二行')
  expect(field('第 1 個區域的代碼')).toHaveValue('A')
  expect(button('儲存變更')).toBeDisabled()
})

test('後端拒絕時保留輸入並說明原因', async () => {
  const { mock } = startDraft()
  const { user } = await openManager()
  await user.click(button('移除第 1 個區域'))
  await save(user)
  expect(await screen.findByText('區域已有座位，無法移除')).toBeInTheDocument()
  expect(field('第 1 個區域的代碼')).toHaveValue('B')

  mock.activeImports.set(2, 88)
  await save(user)
  expect(await screen.findByText('座位匯入進行中')).toBeInTheDocument()
  expect(button('儲存變更')).toBeEnabled()
})

test('匯入中仍可修改區域以外的欄位', async () => {
  const { mock } = startDraft()
  mock.activeImports.set(2, 88)
  const { user } = await openManager()
  await replace(user, field('場地'), '範例劇場')
  await save(user)
  await waitFor(() => expect(mock.getEvent(ADMIN, 2).venue).toBe('範例劇場'))
})

test('已被刪除時說明原因，並保留輸入的內容', async () => {
  const { mock } = startDraft()
  const { user } = await openManager()
  await replace(user, field('標題'), '新標題')
  mock.deleteEvent(ADMIN, 2)
  await save(user)
  expect(await screen.findByText('找不到這場活動')).toBeInTheDocument()
  expect(field('標題')).toHaveValue('新標題')
})

test('儲存沒有收到回應但其實已成功時，自動確認並以新的 version 繼續', async () => {
  const { mock } = startDraft()
  server.use(
    http.patch(
      api('/events/2'),
      async ({ request }) => {
        mock.updateEvent(OWNER, 2, (await request.json()) as Record<string, unknown>)
        return HttpResponse.error()
      },
      { once: true },
    ),
  )
  const { user } = await openManager()
  await replace(user, field('標題'), '新標題')
  await save(user)
  expect(await screen.findByText('沒有未儲存的變更')).toBeInTheDocument()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  await replace(user, field('場地'), '新場地')
  await save(user)
  await waitFor(() => expect(mock.getEvent(ADMIN, 2)).toMatchObject({ venue: '新場地', version: 3 }))
})

// ---- 編輯衝突 ----

test('儲存期間離開再回來，顯示為仍在儲存，完成後為最新的內容', async () => {
  const { mock } = startDraft()
  let release: () => void = () => undefined
  const isReleased = new Promise<void>((done) => (release = done))
  server.use(
    http.patch(api('/events/2'), async ({ request }) => {
      const changes = (await request.json()) as never
      await isReleased
      return HttpResponse.json({ ...mock.updateEvent(OWNER, 2, changes), server_time: fromNow(0) })
    }),
  )
  const { user, router } = await openManager()
  await user.type(field('標題'), 'x')
  await save(user)
  await user.click(button('查看活動頁'))
  await user.click(await screen.findByRole('button', { name: '捨棄並離開' }))
  await screen.findByRole('button', { name: '管理活動' })
  await act(() => router.navigate('/events/2/manage'))
  await screen.findByText('管理活動，活動編號 2')
  // 此時的操作會被忽略，因此必須看得出仍在處理
  expect(button('儲存變更')).toHaveClass('ant-btn-loading')
  expect(field('標題')).toBeDisabled()
  expect(button('刪除活動')).toBeDisabled()
  release()
  await waitFor(() => expect(field('標題')).toHaveValue('新年爵士夜x'))
  expect(field('標題')).toBeEnabled()
  expect(button('儲存變更')).not.toHaveClass('ant-btn-loading')
  expect(screen.getByText('沒有未儲存的變更')).toBeInTheDocument()
})

test('背景重新查詢不覆蓋輸入，也不更新送出的 version', async () => {
  const { mock } = startDraft()
  const sent = recordRequests('PATCH')
  const app = await openManager()
  await replace(app.user, field('標題'), '我的標題')
  editElsewhere(mock, { title: '對方的標題', venue: '對方的場地' }, 1)
  await refetch(app)
  expect(field('標題')).toHaveValue('我的標題')
  expect(field('場地')).toHaveValue('範例音樂廳')

  await save(app.user)
  expect(await screen.findByText('這場活動剛被其他人修改')).toBeInTheDocument()
  expect(sent[0]?.body).toEqual({ version: 1, title: '我的標題' })
  expect(mock.getEvent(ADMIN, 2)).toMatchObject({ title: '對方的標題', version: 2 })
})

test('捨棄變更時，換成背景已取得的最新內容', async () => {
  const { mock } = startDraft()
  const app = await openManager()
  await app.user.type(field('標題'), 'x')
  editElsewhere(mock, { title: '對方的標題' }, 1)
  await refetch(app)
  expect(field('標題')).toHaveValue('新年爵士夜x')
  await app.user.click(button('捨棄變更'))
  expect(field('標題')).toHaveValue('對方的標題')
})

test('沒有輸入時，背景重新查詢更新為最新的內容與 version', async () => {
  const { mock } = startDraft()
  const app = await openManager()
  editElsewhere(mock, { title: '對方的標題' }, 1)
  await refetch(app)
  expect(field('標題')).toHaveValue('對方的標題')
  await replace(app.user, field('場地'), '我的場地')
  await save(app.user)
  await waitFor(() =>
    expect(mock.getEvent(ADMIN, 2)).toMatchObject({ title: '對方的標題', venue: '我的場地' }),
  )
})

test('衝突後查看最新版本，逐欄套用原本的輸入並以新的 version 儲存', async () => {
  const { mock } = startDraft()
  const sent = recordRequests('PATCH')
  const { user } = await openManager()
  await replace(user, field('標題'), '加演場')
  await replace(user, field('場地'), '我的場地')
  await replace(user, price(3), '1000')
  editElsewhere(
    mock,
    {
      title: '特別場',
      category: '音樂節',
      zones: [
        { zone_code: 'A', price: 2800 },
        { zone_code: 'B', price: 2000 },
        { zone_code: 'C', price: 900 },
      ],
    },
    1,
  )
  await save(user)
  // 使用者要求之前，不載入最新版本
  const view = await screen.findByRole('button', { name: '查看最新版本' })
  expect(field('標題')).toHaveValue('加演場')
  expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('新年爵士夜')
  await user.click(view)

  expect(await screen.findByText('已載入最新版本')).toBeInTheDocument()
  expect(field('標題')).toHaveValue('特別場')
  expect(screen.getByRole('combobox', { name: '分類' })).toHaveValue('音樂節')
  expect(price(2)).toHaveValue('2,000')
  expect(screen.getByText('你原本的輸入：加演場')).toBeInTheDocument()
  expect(screen.getByText('你原本的輸入：我的場地')).toBeInTheDocument()
  expect(screen.getByText('你原本的輸入：A 2,800、B 1,800、C 1,000')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '套用原本的分類' })).not.toBeInTheDocument()
  expect(button('儲存變更')).toBeDisabled()
  // 尚未套用的輸入也會因離開而遺失
  expect(window.dispatchEvent(new Event('beforeunload', { cancelable: true }))).toBe(false)

  await user.click(button('套用原本的標題'))
  await user.click(button('套用原本的區域與票價'))
  expect(field('標題')).toHaveValue('加演場')
  expect(price(3)).toHaveValue('1,000')
  expect(screen.queryByText('你原本的輸入：加演場')).not.toBeInTheDocument()
  await user.click(button('套用原本的場地'))
  // 全部套用後，表單不再是最新版本的內容
  expect(screen.getByText('表單中有尚未儲存的變更，請確認後再儲存。')).toBeInTheDocument()
  await replace(user, field('場地'), '範例音樂廳')
  await save(user)
  await waitFor(() => expect(button('儲存變更')).toBeDisabled())
  expect(sent[1]?.body).toEqual({
    version: 2,
    title: '加演場',
    zones: [
      { zone_code: 'A', price: 2800 },
      { zone_code: 'B', price: 1800 },
      { zone_code: 'C', price: 1000 },
    ],
  })
  // 沒有套用的場地維持對方的版本
  expect(mock.getEvent(ADMIN, 2)).toMatchObject({ venue: '範例音樂廳', category: '音樂節', version: 3 })
})

test('套用後再次衝突，仍保留已套用與尚未套用的輸入', async () => {
  const { mock } = startDraft()
  const { user } = await openManager()
  await replace(user, field('標題'), '我的標題')
  await replace(user, field('場地'), '我的場地')
  editElsewhere(mock, { title: '對方 1', venue: '對方場地 1' }, 1)
  await save(user)
  await user.click(await screen.findByRole('button', { name: '查看最新版本' }))
  await user.click(await screen.findByRole('button', { name: '套用原本的標題' }))

  editElsewhere(mock, { title: '對方 2' }, 2)
  await save(user)
  await user.click(await screen.findByRole('button', { name: '查看最新版本' }))
  await waitFor(() => expect(field('標題')).toHaveValue('對方 2'))
  expect(field('場地')).toHaveValue('對方場地 1')
  await user.click(button('套用原本的標題'))
  await user.click(button('套用原本的場地'))
  await save(user)
  await waitFor(() =>
    expect(mock.getEvent(ADMIN, 2)).toMatchObject({ title: '我的標題', venue: '我的場地', version: 4 }),
  )
})

test('無法載入最新版本時保留輸入，可再試一次', async () => {
  const { mock } = startDraft()
  const { user } = await openManager()
  await replace(user, field('標題'), '我的標題')
  editElsewhere(mock, { title: '對方的標題' }, 1)
  server.use(http.get(api('/events/2'), () => errorResponse(403, 'something_new')))
  await save(user)
  await user.click(await screen.findByRole('button', { name: '查看最新版本' }))
  expect(await screen.findByText('系統發生錯誤，請再試一次')).toBeInTheDocument()
  expect(field('標題')).toHaveValue('我的標題')
  server.use(http.get(api('/events/2'), () => HttpResponse.json({ ...mock.getEvent(OWNER, 2), server_time: fromNow(0) })))
  await user.click(button('查看最新版本'))
  await waitFor(() => expect(field('標題')).toHaveValue('對方的標題'))
})

test('修改區域時對方已發布：換成發布的內容並唯讀，其他欄位保留輸入', async () => {
  const { mock } = startDraft()
  const sent = recordRequests('PATCH')
  const { user } = await openManager()
  await replace(user, field('標題'), '我的標題')
  await replace(user, price(1), '1')
  editElsewhere(mock, { venue: '對方的場地', zones: [{ zone_code: 'A', price: 3000 }, { zone_code: 'B', price: 1800 }] }, 1)
  publishElsewhere(mock, 2)
  await save(user)

  expect(await screen.findByText('活動已發布，無法再修改')).toBeInTheDocument()
  expect(price(1)).toHaveValue('3,000')
  expect(price(1)).toBeDisabled()
  expect(field('開賣時間')).toBeDisabled()
  expect(screen.getByText('尚未開賣')).toBeInTheDocument()
  expect(field('標題')).toHaveValue('我的標題')
  // 尚未查看最新版本，不可蓋掉對方的修改
  await save(user)
  expect(await screen.findByText('這場活動剛被其他人修改')).toBeInTheDocument()
  expect(sent[1]?.body).toEqual({ version: 1, title: '我的標題' })

  await user.click(button('查看最新版本'))
  await user.click(await screen.findByRole('button', { name: '套用原本的標題' }))
  expect(field('場地')).toHaveValue('對方的場地')
  await save(user)
  await waitFor(() =>
    expect(mock.getEvent(ADMIN, 2)).toMatchObject({ title: '我的標題', venue: '對方的場地', version: 4 }),
  )
})

test('只修改區域而對方已發布時，直接換成發布的內容', async () => {
  const { mock } = startDraft()
  const { user } = await openManager()
  await replace(user, price(1), '1')
  publishElsewhere(mock, 1)
  await save(user)
  expect(await screen.findByText(/你對區域與售票時間的修改沒有儲存/)).toBeInTheDocument()
  expect(price(1)).toHaveValue('2,800')
  expect(screen.queryByRole('button', { name: '查看最新版本' })).not.toBeInTheDocument()
  // 之後修改標題時使用發布後的 version
  await replace(user, field('標題'), '新標題')
  await save(user)
  await waitFor(() => expect(mock.getEvent(ADMIN, 2).title).toBe('新標題'))
})

test('只修改標題而對方已發布時，查看後區域改為唯讀', async () => {
  const { mock } = startDraft()
  const { user } = await openManager()
  await replace(user, field('標題'), '我的標題')
  publishElsewhere(mock, 1)
  await save(user)
  await user.click(await screen.findByRole('button', { name: '查看最新版本' }))
  await screen.findByText('活動已發布，售票時間與區域不能修改。')
  await user.click(button('套用原本的標題'))
  await save(user)
  await waitFor(() => expect(mock.getEvent(ADMIN, 2).title).toBe('我的標題'))
})

// ---- 已發布 ----

test('發布後區域與時間唯讀，其餘仍可修改', async () => {
  // 開賣前就提前結束售票，結束早於開始
  const { mock } = startDraft('user', { status: 'published', sale_starts_at: END, sale_ends_at: START })
  const sent = recordRequests('PATCH')
  const { user } = await openManager()
  for (const input of [field('開賣時間'), field('售票結束時間'), field('第 1 個區域的代碼'), price(1)]) {
    expect(input).toBeDisabled()
  }
  expect(screen.queryByRole('button', { name: '新增區域' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /^移除/ })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '發布活動' })).not.toBeInTheDocument()
  await replace(user, field('描述（選填）'), '入場時請出示訂單編號')
  await save(user)
  await waitFor(() => expect(mock.getEvent(ADMIN, 2).description).toBe('入場時請出示訂單編號'))
  expect(sent[0]?.body).toEqual({ version: 1, description: '入場時請出示訂單編號' })
})

// ---- 發布 ----

test('有未儲存的變更時不可發布', async () => {
  startDraft()
  const { user } = await openManager()
  expect(button('發布活動')).toBeEnabled()
  await user.type(field('標題'), 'x')
  expect(button('發布活動')).toBeDisabled()
  expect(screen.getByText('儲存變更後才能發布')).toBeInTheDocument()
})

test('發布視窗列出最新的座位數與沒有座位的區域，發布後活動頁重新取得座位', async () => {
  const { mock } = startDraft()
  // 先開過草稿的活動頁，留下 C 區沒有座位的快取
  const { user, router } = renderApp('/events/2')
  expect(await screen.findByRole('button', { name: /C 區/ })).toHaveTextContent('0')
  await user.click(button('管理活動'))
  await screen.findByText('管理活動，活動編號 2')
  mock.importSeats(2, regularZone('B', 0, 1, 7))

  const { element, confirm } = await openDialog(user, '發布活動')
  await waitFor(() => expect(element).toHaveTextContent('目前共 20 個座位：A 區 10、B 區 10。'))
  expect(element).toHaveTextContent('C 區沒有座位')
  expect(element).toHaveTextContent('2040/01/05 12:00 開賣')
  expect(element).not.toHaveTextContent('發布後立即開賣')

  // 視窗開啟之後才完成的匯入
  mock.importSeats(2, regularZone('C', 0, 1, 6))
  await confirm()
  await waitFor(() => expect(screen.queryByRole('button', { name: '發布活動' })).not.toBeInTheDocument())
  expect(price(1)).toBeDisabled()
  await router.navigate('/events/2')
  await waitFor(() => expect(screen.getByRole('button', { name: /C 區/ })).toHaveTextContent('6'))
})

test.each([
  ['先看過草稿的活動頁', '/events/2'],
  ['先開過發布視窗', '/events/2/manage'],
])('由其他人匯入並發布後，活動頁重新取得座位：%s', async (_, path) => {
  const { mock } = startDraft()
  const app = renderApp(path)
  if (path === '/events/2') {
    expect(await screen.findByRole('button', { name: /C 區/ })).toHaveTextContent('0')
    await app.user.click(button('管理活動'))
    await screen.findByText('管理活動，活動編號 2')
  } else {
    await screen.findByText('管理活動，活動編號 2')
    const { element } = await openDialog(app.user, '發布活動')
    await waitFor(() => expect(element).toHaveTextContent('C 區沒有座位'))
    await app.user.click(within(element).getByRole('button', { name: '返回編輯' }))
  }
  mock.importSeats(2, regularZone('C', 0, 1, 6))
  publishElsewhere(mock, 1)
  await refetch(app)
  await waitFor(() => expect(price(1)).toBeDisabled())
  await app.user.click(button('查看活動頁'))
  await waitFor(() => expect(screen.getByRole('button', { name: /C 區/ })).toHaveTextContent('6'))
})

test('尚未套用的輸入：發布前說明哪些不能再套用，發布後保留其他欄位', async () => {
  const { mock } = startDraft()
  const { user } = await openManager()
  await replace(user, field('標題'), '我的標題')
  await replace(user, price(3), '1000')
  editElsewhere(mock, { title: '對方的標題' }, 1)
  await save(user)
  await user.click(await screen.findByRole('button', { name: '查看最新版本' }))
  expect(await screen.findByText('原本的輸入尚未套用')).toBeInTheDocument()

  const { element, confirm } = await openDialog(user, '發布活動')
  await waitFor(() => expect(element).toHaveTextContent('目前共'))
  expect(element).toHaveTextContent('你原本輸入的區域與票價尚未套用')
  await confirm()
  await waitFor(() => expect(price(3)).toBeDisabled())
  expect(screen.queryByText(/^你原本的輸入：A/)).not.toBeInTheDocument()
  await user.click(button('套用原本的標題'))
  await save(user)
  await waitFor(() => expect(mock.getEvent(ADMIN, 2)).toMatchObject({ title: '我的標題', version: 4 }))
})

test('可捨棄尚未套用的輸入', async () => {
  const { mock } = startDraft()
  const { user } = await openManager()
  await replace(user, field('標題'), '我的標題')
  editElsewhere(mock, { title: '對方的標題' }, 1)
  await save(user)
  await user.click(await screen.findByRole('button', { name: '查看最新版本' }))
  await screen.findByText('你原本的輸入：我的標題')
  await user.click(button('捨棄變更'))
  expect(screen.queryByText('你原本的輸入：我的標題')).not.toBeInTheDocument()
  expect(field('標題')).toHaveValue('對方的標題')
  expect(screen.getByText('沒有未儲存的變更')).toBeInTheDocument()
  expect(window.dispatchEvent(new Event('beforeunload', { cancelable: true }))).toBe(true)
})

test('輸入時間後，在離開欄位之前就視為有未儲存的變更', async () => {
  startDraft()
  const sent = recordRequests('PATCH')
  const { user } = await openManager()
  await user.clear(field('售票結束時間'))
  await user.type(field('售票結束時間'), '2040-01-21 18:00')
  expect(field('售票結束時間')).toHaveFocus()
  expect(screen.getByText('有尚未儲存的變更')).toBeInTheDocument()
  expect(button('發布活動')).toBeDisabled()
  await save(user)
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]?.body).toEqual({
    version: 1,
    sale_ends_at: new Date(2040, 0, 21, 18, 0).toISOString(),
  })
})

test.each([
  ['還沒開賣，但這台電腦快了兩小時', 3600, -7200, false],
  ['已過開賣時間，但這台電腦慢了兩小時', -3600, 7200, true],
])('以伺服器時間判斷是否會立即開賣：%s', async (_, startsIn, offset, isImmediate) => {
  // 以伺服器的時間為準，因此兩者都要換算
  const at = (seconds: number) => fromNow(offset + seconds)
  const { mock } = startDraft('user', { sale_starts_at: at(startsIn), sale_ends_at: at(86_400) })
  server.use(
    http.get(api('/events/2'), () =>
      HttpResponse.json({ ...mock.getEvent(OWNER, 2), server_time: at(0) }),
    ),
  )
  const { user } = await openManager()
  const { element } = await openDialog(user, '發布活動')
  await waitFor(() => expect(element).toHaveTextContent('目前共 13 個座位'))
  expect(element.textContent.includes('發布後立即開賣')).toBe(isImmediate)
})

test('無法取得座位數時不可發布，也不顯示為沒有座位', async () => {
  startDraft()
  // 留下快取，確認失敗時不使用
  const { user } = renderApp('/events/2')
  await user.click(await screen.findByRole('button', { name: '管理活動' }))
  await screen.findByText('管理活動，活動編號 2')
  server.use(
    http.get(api('/events/2/seats/layout'), () => errorResponse(403, 'something_new'), { once: true }),
  )
  const { element } = await openDialog(user, '發布活動')
  expect(await within(element).findByText('無法取得座位數')).toBeInTheDocument()
  expect(element).not.toHaveTextContent('沒有座位')
  expect(element).not.toHaveTextContent('目前共')
  expect(within(element).getByRole('button', { name: '發布活動' })).toBeDisabled()
  await user.click(within(element).getByRole('button', { name: '重新取得座位數' }))
  await waitFor(() => expect(element).toHaveTextContent('目前共 13 個座位'))
  expect(within(element).getByRole('button', { name: '發布活動' })).toBeEnabled()
})

test('再次開啟發布視窗時，重新取得座位數之前不可發布，也不顯示先前的座位數', async () => {
  startDraft()
  const { user } = await openManager()
  const first = await openDialog(user, '發布活動')
  await waitFor(() => expect(first.element).toHaveTextContent('目前共 13 個座位'))
  await user.click(within(first.element).getByRole('button', { name: '返回編輯' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())

  server.use(http.get(api('/events/2/seats/layout'), () => delay('infinite')))
  const { element } = await openDialog(user, '發布活動')
  expect(element).toHaveTextContent('正在取得目前的座位數')
  expect(within(element).getByRole('button', { name: '發布活動' })).toBeDisabled()
})

test('視窗開啟期間對方修改了活動：不發布，查看最新版本後才能再次發布', async () => {
  const { mock } = startDraft()
  const sent = recordRequests('POST')
  const app = await openManager()
  const { element, confirm } = await openDialog(app.user, '發布活動')
  await waitFor(() => expect(element).toHaveTextContent('目前共'))
  editElsewhere(mock, { title: '對方的標題', sale_ends_at: fromNow(86_400 * 9000) }, 1)
  // 背景更新不可讓使用者以沒有看過的內容發布
  await refetch(app)
  expect(element).toHaveTextContent('新年爵士夜')
  await confirm()
  expect(await within(element).findByText('這場活動剛被其他人修改')).toBeInTheDocument()
  expect(sent[0]?.body).toEqual({ version: 1 })
  expect(element).not.toHaveTextContent('你的內容尚未儲存')
  expect(within(element).queryByRole('button', { name: '發布活動' })).not.toBeInTheDocument()

  await app.user.click(within(element).getByRole('button', { name: '查看最新版本' }))
  await waitFor(() => expect(field('標題')).toHaveValue('對方的標題'))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  expect(button('發布活動')).toHaveFocus()
  const again = await openDialog(app.user, '發布活動')
  await waitFor(() => expect(again.element).toHaveTextContent('目前共'))
  await again.confirm()
  await waitFor(() => expect(mock.getEvent(ADMIN, 2).status).toBe('published'))
  // 已沒有「發布活動」的按鈕
  await waitFor(() => expect(screen.getByRole('heading', { name: '對方的標題' })).toHaveFocus())
})

test('查看最新版本的載入期間不可發布，避免發布沒有看過的內容', async () => {
  const { mock } = startDraft()
  const { user } = await openManager()
  await user.type(field('標題'), 'x')
  editElsewhere(mock, { zones: [{ zone_code: 'A', price: 1 }, { zone_code: 'B', price: 1800 }] }, 1)
  let release: () => void = () => undefined
  const isReleased = new Promise<void>((done) => (release = done))
  server.use(
    http.get(api('/events/2'), async () => {
      await isReleased
      return HttpResponse.json({ ...mock.getEvent(OWNER, 2), server_time: fromNow(0) })
    }),
  )
  await save(user)
  await screen.findByText('這場活動剛被其他人修改')
  await user.type(field('標題'), '{Backspace}')
  expect(button('發布活動')).toBeEnabled()
  await user.click(button('查看最新版本'))
  expect(button('發布活動')).toBeDisabled()
  release()
  await waitFor(() => expect(price(1)).toHaveValue('1'))
  expect(button('發布活動')).toBeEnabled()
})

test('發布視窗內無法載入最新版本時說明原因，可再試一次', async () => {
  const { mock } = startDraft()
  const { user } = await openManager()
  const { element, confirm } = await openDialog(user, '發布活動')
  await waitFor(() => expect(element).toHaveTextContent('目前共'))
  editElsewhere(mock, { title: '對方的標題' }, 1)
  await confirm()
  const view = await within(element).findByRole('button', { name: '查看最新版本' })
  server.use(
    http.get(api('/events/2'), () => errorResponse(403, 'something_new'), { once: true }),
  )
  await user.click(view)
  expect(await within(element).findByText('系統發生錯誤，請再試一次')).toBeInTheDocument()
  expect(element).toBeInTheDocument()
  await user.click(within(element).getByRole('button', { name: '查看最新版本' }))
  await waitFor(() => expect(field('標題')).toHaveValue('對方的標題'))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
})

test('對方修改後已先發布時，說明內容與確認的不同', async () => {
  const { mock } = startDraft()
  const { user } = await openManager()
  const { element, confirm } = await openDialog(user, '發布活動')
  await waitFor(() => expect(element).toHaveTextContent('目前共'))
  editElsewhere(mock, { zones: [{ zone_code: 'A', price: 1 }, { zone_code: 'B', price: 1800 }] }, 1)
  publishElsewhere(mock, 2)
  await confirm()
  expect(await screen.findByText('活動已發布，但內容與你確認的不同')).toBeInTheDocument()
  expect(screen.queryByText('活動已發布')).not.toBeInTheDocument()
  expect(price(1)).toHaveValue('1')
  expect(price(1)).toBeDisabled()
})

test.each([
  ['event_has_no_seats', '還沒有座位，無法發布', true],
  ['sale_period_ended', '售票結束時間已過，無法發布', true],
  ['import_in_progress', '座位匯入進行中', true],
  ['event_already_published', '活動已發布，無法再修改', false],
  ['not_found', '找不到這個頁面', false],
])('發布得到 %s 時說明原因', async (code, title, canRetry) => {
  const { mock } = startDraft()
  if (code === 'event_has_no_seats') {
    mock.addEvent({ ...mock.getEvent(ADMIN, 2) }, [regularZone('A', 2800, 0, 0)])
  } else if (code === 'sale_period_ended') {
    editElsewhere(mock, { sale_starts_at: fromNow(-200), sale_ends_at: fromNow(-100) }, 1)
  } else if (code === 'import_in_progress') {
    mock.activeImports.set(2, 88)
  } else {
    // 後端的發布不會回覆 event_already_published，因此直接模擬
    server.use(http.post(api('/events/2/publish'), () => errorResponse(409, code)))
  }
  const { user } = await openManager()
  const { element, confirm } = await openDialog(user, '發布活動')
  await waitFor(() => expect(element).toHaveTextContent(/目前共|目前沒有任何座位/))
  await confirm()
  expect(await within(element).findByText(title)).toBeInTheDocument()
  expect(within(element).queryAllByRole('button', { name: '發布活動' })).toHaveLength(canRetry ? 1 : 0)
  await user.click(within(element).getByRole('button', { name: '返回編輯' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  expect(button('發布活動')).toBeEnabled()
})

test('發布沒有收到回應時可再次發布，已發布時視為成功', async () => {
  const { mock } = startDraft()
  server.use(
    http.post(
      api('/events/2/publish'),
      () => {
        publishElsewhere(mock, 1)
        return HttpResponse.error()
      },
      { once: true },
    ),
  )
  const { user } = await openManager()
  const { element, confirm } = await openDialog(user, '發布活動')
  await waitFor(() => expect(element).toHaveTextContent('目前共'))
  await confirm()
  expect(await within(element).findByText('無法連線到系統')).toBeInTheDocument()
  await confirm()
  expect(await screen.findByText('活動已發布')).toBeInTheDocument()
  expect(screen.queryByText('活動已發布，但內容與你確認的不同')).not.toBeInTheDocument()
  await waitFor(() => expect(price(1)).toBeDisabled())
})

test('發布其實已成功但沒有收到回應時，關閉視窗後顯示為已發布', async () => {
  const { mock } = startDraft()
  server.use(
    http.post(api('/events/2/publish'), () => {
      publishElsewhere(mock, 1)
      return HttpResponse.error()
    }),
  )
  const { user } = await openManager()
  const { element, confirm } = await openDialog(user, '發布活動')
  await waitFor(() => expect(element).toHaveTextContent('目前共'))
  await confirm()
  await within(element).findByText('無法連線到系統')
  await user.click(within(element).getByRole('button', { name: '返回編輯' }))
  expect(await screen.findByText('活動已發布，售票時間與區域不能修改。')).toBeInTheDocument()
  await waitFor(() => expect(screen.getByRole('heading', { name: '新年爵士夜' })).toHaveFocus())
})

test('發布之前送出的查詢較晚回應時，不會覆蓋發布的結果', async () => {
  startDraft()
  const { user, queryClient } = await openManager()
  const { queryKey } = eventQuery(2)
  const draft = queryClient.getQueryData(queryKey)
  let respond: () => void = () => undefined
  let isSent = false
  const isReleased = new Promise<void>((done) => (respond = done))
  server.use(
    http.get(
      api('/events/2'),
      async () => {
        isSent = true
        await isReleased
        return HttpResponse.json(draft)
      },
      { once: true },
    ),
  )
  act(() => void queryClient.invalidateQueries({ queryKey }))
  await waitFor(() => expect(isSent).toBe(true))
  const { element, confirm } = await openDialog(user, '發布活動')
  await waitFor(() => expect(element).toHaveTextContent('目前共'))
  await confirm()
  await screen.findByText('活動已發布，不能再匯入座位。')
  await act(async () => {
    respond()
    await delay(200)
  })
  expect(screen.getByText('活動已發布，不能再匯入座位。')).toBeInTheDocument()
  expect(queryClient.getQueryData(queryKey)).toMatchObject({ status: 'published' })
})

// ---- 刪除 ----

test('刪除後回到我的活動，不再查詢已刪除的活動', async () => {
  const { mock } = startDraft()
  const { user, currentPath, queryClient } = await openManager()
  // 有未儲存的變更也可以刪除，不再詢問是否離開
  await user.type(field('標題'), 'x')
  const { element, confirm } = await openDialog(user, '刪除活動')
  expect(element).toHaveTextContent('座位、匯入紀錄與報表會一併刪除')
  const requested = recordRequests('GET')
  await confirm()
  expect(await screen.findByText('已刪除「新年爵士夜」')).toBeInTheDocument()
  await waitFor(() => expect(currentPath()).toBe('/events?mine=true'))
  expect(await screen.findByText('沒有符合條件的活動')).toBeInTheDocument()
  expect(() => mock.getEvent(ADMIN, 2)).toThrow()
  expect(queryClient.getQueryData(eventQuery(2).queryKey)).toBeUndefined()
  expect(requested.map(({ path }) => path)).toEqual(['/events'])
})

test('由列表進入並刪除後，列表更新失敗也不顯示已刪除的活動', async () => {
  startDraft()
  const { user } = renderApp('/events?mine=true')
  await user.click(await screen.findByRole('link', { name: /新年爵士夜/ }))
  await screen.findByText('管理活動，活動編號 2')
  server.use(http.get(api('/events'), () => errorResponse(404, 'not_found')))
  await (await openDialog(user, '刪除活動')).confirm()
  await screen.findByText('已刪除「新年爵士夜」')
  expect(await screen.findByText('找不到這個頁面')).toBeInTheDocument()
  expect(screen.queryByRole('link', { name: /新年爵士夜/ })).not.toBeInTheDocument()
})

test.each([
  ['發布活動', '返回編輯'],
  ['刪除活動', '保留活動'],
] as const)('關閉「%s」的視窗後，focus 回到原本的按鈕', async (name, cancel) => {
  startDraft()
  const { user } = await openManager()
  const { element } = await openDialog(user, name)
  await user.click(within(element).getByRole('button', { name: cancel }))
  await waitFor(() => expect(button(name)).toHaveFocus())
  await openDialog(user, name)
  await user.keyboard('{Escape}')
  await waitFor(() => expect(button(name)).toHaveFocus())
})

test('刪除進行中就返回列表時，刪除成功後列表不再顯示該活動', async () => {
  const { mock } = startDraft()
  let release = () => {}
  const isReleased = new Promise<void>((done) => (release = done))
  server.use(
    http.delete(api('/events/2'), async () => {
      await isReleased
      mock.deleteEvent(OWNER, 2)
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const { user, router, queryClient } = renderApp('/events?mine=true')
  await user.click(await screen.findByRole('link', { name: /新年爵士夜/ }))
  await screen.findByText('管理活動，活動編號 2')
  const { confirm } = await openDialog(user, '刪除活動')
  await confirm()
  await act(() => router.navigate(-1))
  // 列表在刪除完成之前就已重新取得
  await waitFor(() => expect(queryClient.isFetching()).toBe(0))
  expect(screen.getByRole('link', { name: /新年爵士夜/ })).toBeInTheDocument()
  release()
  await waitFor(() =>
    expect(screen.queryByRole('link', { name: /新年爵士夜/ })).not.toBeInTheDocument(),
  )
})

test('已有訂單時無法刪除，只能關閉視窗', async () => {
  const { mock } = startDraft('user', {
    status: 'published',
    sale_starts_at: fromNow(-60),
    sale_ends_at: fromNow(3600),
  })
  const order = mock.createOrder(ADMIN, { event_id: 2, zone_code: 'A', quantity: 1 }, 'key').order
  mock.cancelOrder(ADMIN, order.id)
  const { user, currentPath } = await openManager()
  const { element, confirm } = await openDialog(user, '刪除活動')
  await confirm()
  expect(await within(element).findByText('已有訂單，無法刪除活動')).toBeInTheDocument()
  expect(within(element).queryByRole('button', { name: '刪除活動' })).not.toBeInTheDocument()
  await user.click(within(element).getByRole('button', { name: '關閉' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  expect(currentPath()).toBe('/events/2/manage')
})

test('刪除時已不存在，視為已刪除', async () => {
  const { mock } = startDraft()
  const { user, currentPath } = await openManager()
  const { confirm } = await openDialog(user, '刪除活動')
  mock.deleteEvent(ADMIN, 2)
  await confirm()
  await waitFor(() => expect(currentPath()).toBe('/events?mine=true'))
})

test('匯入中無法刪除，完成後可再試一次', async () => {
  const { mock } = startDraft()
  mock.activeImports.set(2, 88)
  const { user, currentPath } = await openManager()
  const { element, confirm } = await openDialog(user, '刪除活動')
  await confirm()
  expect(await within(element).findByText('座位匯入進行中')).toBeInTheDocument()
  mock.activeImports.clear()
  await confirm()
  await waitFor(() => expect(currentPath()).toBe('/events?mine=true'))
})

// ---- 權限與離開 ----

test('Admin 可管理他人的草稿，返回時為所有活動', async () => {
  startDraft('admin')
  const { user, currentPath } = await openManager()
  await user.click(screen.getByRole('link', { name: '返回活動列表' }))
  await waitFor(() => expect(currentPath()).toBe('/events'))
})

test('他人已發布的活動沒有管理權限，他人的草稿視為不存在', async () => {
  const { mock } = startDraft()
  mock.addEvent({ id: 3, status: 'draft' }, [regularZone('A', 1, 1, 1)])
  const sent = recordRequests('GET')
  const { router } = renderApp('/events/1/manage')
  expect(await screen.findByText('沒有權限執行此操作')).toBeInTheDocument()
  // 匯入區塊失敗時也顯示相同的文字，因此另外確認沒有表單，也沒有查詢匯入紀錄
  expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
  expect(sent.map(({ path }) => path)).toEqual(['/auth/me', '/events/1'])
  await act(() => router.navigate('/events/3/manage'))
  expect(await screen.findByText('找不到這個頁面')).toBeInTheDocument()
  await act(() => router.navigate('/events/abc/manage'))
  expect(await screen.findByText('找不到這個頁面')).toBeInTheDocument()
})

test('被改為 Viewer 的建立者不可管理自己的活動', async () => {
  const { auth } = startDraft('user', { status: 'published' })
  auth.current = { ...OWNER, role: 'viewer' }
  renderApp('/events/2/manage')
  expect(await screen.findByText('沒有權限執行此操作')).toBeInTheDocument()
})

test('編輯途中被改為 Viewer，儲存後顯示沒有權限', async () => {
  const { auth } = startDraft()
  const { user } = await openManager()
  await user.type(field('標題'), 'x')
  auth.current = { ...OWNER, role: 'viewer' }
  await save(user)
  await waitFor(() => expect(screen.queryByRole('textbox')).not.toBeInTheDocument())
  expect(screen.getByRole('main')).toHaveTextContent('沒有權限執行此操作')
})

test('登入失效時直接前往登入頁，不詢問是否離開', async () => {
  const { auth } = startDraft()
  const { user, currentPath } = await openManager()
  await user.type(field('標題'), 'x')
  auth.current = null
  await save(user)
  await waitFor(() => expect(currentPath()).toMatch(/^\/login/))
})

test('有未儲存的變更時，離開前先確認；重新整理由瀏覽器詢問', async () => {
  startDraft()
  const { user, currentPath } = await openManager()
  const leave = () => window.dispatchEvent(new Event('beforeunload', { cancelable: true }))
  expect(leave()).toBe(true)
  await user.type(field('標題'), 'x')
  expect(leave()).toBe(false)
  await user.click(button('查看活動頁'))
  await user.click(await screen.findByRole('button', { name: '繼續編輯' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  expect(field('標題')).toHaveValue('新年爵士夜x')
  await user.click(button('查看活動頁'))
  await user.click(await screen.findByRole('button', { name: '捨棄並離開' }))
  await waitFor(() => expect(currentPath()).toBe('/events/2'))

  // 已沒有會遺失的內容，可以直接登出
  const reloadAt = vi.spyOn(navigation, 'reloadAt').mockReturnValue()
  await user.click(button('登出'))
  await waitFor(() => expect(reloadAt).toHaveBeenCalledWith('/login'))
})

test('有未儲存的變更時，登出前先確認', async () => {
  const { auth } = startDraft()
  const reloadAt = vi.spyOn(navigation, 'reloadAt').mockReturnValue()
  const leave = () => window.dispatchEvent(new Event('beforeunload', { cancelable: true }))
  const sent = recordRequests('POST')
  const { user } = await openManager()
  await user.type(field('標題'), 'x')
  await user.click(button('登出'))
  await user.click(await screen.findByRole('button', { name: '繼續編輯' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  // 仍在登入中，可以繼續儲存
  expect(sent).toEqual([])
  expect(field('標題')).toHaveValue('新年爵士夜x')

  // 登出失敗時仍保留輸入，且離開前仍會詢問
  server.use(http.post(api('/auth/logout'), () => errorResponse(503, 'service_unavailable'), { once: true }))
  await user.click(button('登出'))
  await user.click(await screen.findByRole('button', { name: '捨棄並離開' }))
  expect(await screen.findByText(/^登出失敗/)).toBeInTheDocument()
  expect(field('標題')).toHaveValue('新年爵士夜x')
  expect(leave()).toBe(false)

  await user.click(button('登出'))
  await user.click(await screen.findByRole('button', { name: '捨棄並離開' }))
  await waitFor(() => expect(reloadAt).toHaveBeenCalledWith('/login'))
  expect(auth.current).toBeNull()
  // 已經確認過，瀏覽器不再詢問一次
  expect(leave()).toBe(true)
  reloadAt.mockRestore()
})

test('詢問是否離開的期間儲存成功時，說明不會遺失內容', async () => {
  const { mock } = startDraft()
  let release: () => void = () => undefined
  const isReleased = new Promise<void>((done) => (release = done))
  server.use(
    http.patch(api('/events/2'), async ({ request }) => {
      const changes = (await request.json()) as never
      await isReleased
      return HttpResponse.json({ ...mock.updateEvent(OWNER, 2, changes), server_time: fromNow(0) })
    }),
  )
  const { user, currentPath } = await openManager()
  await user.type(field('標題'), 'x')
  await save(user)
  await user.click(button('查看活動頁'))
  const dialog = await screen.findByRole('dialog')
  expect(dialog).toHaveTextContent('你輸入的內容尚未儲存，離開後會遺失。')
  release()
  await waitFor(() => expect(dialog).toHaveTextContent('現在離開不會遺失任何內容。'))
  expect(dialog).not.toHaveTextContent('上傳')
  await user.click(within(dialog).getByRole('button', { name: '離開' }))
  await waitFor(() => expect(currentPath()).toBe('/events/2'))
})

test('儲存期間不可修改，避免遺失輸入', async () => {
  startDraft()
  server.use(http.patch(api('/events/2'), async () => void (await delay(200))))
  const { user } = await openManager()
  await user.type(field('標題'), 'x')
  await save(user)
  expect(field('標題')).toBeDisabled()
  await waitFor(() => expect(field('標題')).toBeEnabled())
  expect(field('標題')).toHaveValue('新年爵士夜x')
})
