import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import type userEvent from '@testing-library/user-event'
import { delay, http, HttpResponse } from 'msw'
import { File as NodeFile } from 'node:buffer'
import { beforeAll, expect, onTestFinished, test, vi } from 'vitest'

import { uploadTimeout } from '@/api/imports'
import type { ImportJob, ImportRowError } from '@/api/types'
import { MOCK_USERS } from '@/mocks/auth'
import { api, errorResponse } from '@/mocks/http'
import { regularZone } from '@/mocks/ticketing'
import { renderApp } from '@/test/renderApp'
import { recordRequests } from '@/test/requests'
import { server } from '@/test/server'
import { fromNow, startTicketing } from '@/test/ticketing'

type User = ReturnType<typeof userEvent.setup>

// jsdom 的 FormData 由 Vitest 轉換後才送出，會遺失檔名，因此使用 Node 的
beforeAll(async () => {
  const form = await new Response(new URLSearchParams()).formData()
  vi.stubGlobal('FormData', form.constructor)
  return () => vi.unstubAllGlobals()
})

const { user: OWNER } = MOCK_USERS
const IMPORTS = '/events/2/imports'

/** 活動 2 為 User 的草稿，A 區有 4 個座位（1 排 1～4 號），B 區沒有。 */
function startDraft(role: keyof typeof MOCK_USERS = 'user', fields = {}) {
  const started = startTicketing(role)
  started.mock.addEvent(
    {
      id: 2,
      title: '新年爵士夜',
      status: 'draft',
      version: 1,
      created_by: OWNER.id,
      sale_starts_at: fromNow(3600),
      sale_ends_at: fromNow(7200),
      ...fields,
    },
    [regularZone('A', 2800, 1, 4), regularZone('B', 1800, 0, 0)],
  )
  const { imports } = started
  return {
    ...started,
    add: (job: Partial<ImportJob> = {}) => imports.addJob({ event_id: 2, ...job }),
    latest: () => {
      const job = imports.jobs.at(-1)
      if (job === undefined) throw new Error('還沒有匯入')
      return job
    },
  }
}

const csv = (...rows: string[]) => ['zone_code,row_label,seat_number', ...rows, ''].join('\n')
const GOOD = csv('B,1,1', 'B,1,2')
/** 第 3 列的區域不存在，第 4 列缺少排別。 */
const BAD = csv('B,2,1', 'Z,2,1', 'B,,1')
const fileOf = (content = GOOD, name = 'seats.csv') =>
  new NodeFile([content], name) as unknown as File

// jsdom 沒有動畫結束的事件，載入的圖示可能一直留在按鈕上
const named = (name: string) => ({ name: (text: string) => text.replace(/^loading /, '') === name })
const button = (name: string) => screen.getByRole('button', named(name))
const picker = () => document.querySelector<HTMLInputElement>('input[type=file]')
/** 匯入中沒有檔案的欄位，須等待結束。 */
const findPicker = () =>
  waitFor(() => {
    const input = picker()
    if (input === null) throw new Error('目前不能選擇檔案')
    return input
  })
const result = (name = 'seats.csv') => screen.findByRole('region', { name: `匯入結果：${name}` })
const title = (name: string) => screen.findByRole('heading', { name })

async function openManager() {
  const app = renderApp('/events/2/manage')
  await screen.findByRole('heading', { name: '座位匯入' })
  await waitFor(() => expect(screen.queryByLabelText('正在取得匯入紀錄')).not.toBeInTheDocument())
  return app
}

async function pick(user: User, file: File) {
  await user.upload(await findPicker(), file)
  await screen.findByRole('button', { name: '移除檔案' })
}
async function upload(user: User, file = fileOf(), mode?: string) {
  await pick(user, file)
  if (mode) await user.click(screen.getByRole('radio', { name: new RegExp(`^${mode}`) }))
  await user.click(button('開始匯入'))
}

const listRequests = () => {
  const sent = recordRequests('GET')
  return () => sent.filter(({ path }) => path === IMPORTS).length
}

// ---- 選擇檔案 ----

test('草稿說明已儲存的區域，沒有選擇檔案時不可開始，也不顯示空的紀錄', async () => {
  startDraft()
  await openManager()
  expect(screen.getByText(/目前為 A、B。/)).toBeInTheDocument()
  expect(button('開始匯入')).toBeDisabled()
  expect(screen.getByRole('radio', { name: /^全部成功才寫入/ })).toBeChecked()
  expect(screen.queryByRole('heading', { name: '匯入紀錄' })).not.toBeInTheDocument()
})

test('不符合的檔案不會取代成可送出的檔案，也不上傳', async () => {
  const { imports } = startDraft()
  const { user } = await openManager()
  await pick(user, fileOf())
  // 拖曳的檔案不受 accept 限制
  fireEvent.drop(await findPicker(), {
    dataTransfer: { files: [fileOf('x', 'seats.xlsx')], items: [] },
  })
  expect(await screen.findByText('副檔名必須是 .csv 或 .json。')).toBeInTheDocument()
  expect(button('開始匯入')).toBeDisabled()

  const large = fileOf()
  Object.defineProperty(large, 'size', { value: 20 * 1024 * 1024 + 1 })
  await user.upload(await findPicker(), large)
  expect(await screen.findByText('檔案超過 20MB')).toBeInTheDocument()
  expect(button('開始匯入')).toBeDisabled()

  await pick(user, fileOf())
  expect(screen.queryByText('檔案超過 20MB')).not.toBeInTheDocument()
  await user.click(button('移除檔案'))
  expect(button('開始匯入')).toBeDisabled()
  expect(imports.jobs).toHaveLength(0)
})

test('可用 Enter 與 Space 開啟選檔視窗', async () => {
  startDraft()
  const { user } = await openManager()
  const open = vi.spyOn(HTMLInputElement.prototype, 'click').mockImplementation(() => undefined)
  screen.getByRole('button', { name: /^拖曳檔案到這裡/ }).focus()
  await user.keyboard('{Enter}')
  expect(open).toHaveBeenCalledTimes(1)
  await user.keyboard(' ')
  expect(open).toHaveBeenCalledTimes(2)
})

test('有未儲存的區域變更時，說明以已儲存的區域檢查', async () => {
  startDraft()
  const { user } = await openManager()
  await user.type(screen.getByRole('textbox', { name: '場地' }), '一樓')
  expect(screen.queryByText('區域有尚未儲存的變更')).not.toBeInTheDocument()
  await user.click(button('新增區域'))
  await user.type(screen.getByRole('textbox', { name: '第 3 個區域的代碼' }), 'VIP')
  expect(await screen.findByText('區域有尚未儲存的變更')).toBeInTheDocument()
  expect(screen.getByText(/匯入時以已儲存的區域檢查，目前為 A、B。/)).toBeInTheDocument()
  expect(screen.queryByText(/目前為.*VIP/)).not.toBeInTheDocument()
})

// ---- 進度 ----

test('依序顯示等待、檢查、寫入與完成，只有寫入階段有百分比，結束後停止查詢', async () => {
  const { imports, latest } = startDraft()
  const lists = listRequests()
  const { user } = await openManager()
  await upload(user)
  const section = await result()
  expect(within(section).getByRole('heading', { name: '等待匯入' })).toBeInTheDocument()
  expect(section).toHaveFocus()
  // 進行中不可開始另一個匯入
  expect(picker()).toBeNull()
  expect(screen.getByText(/目前的匯入結束後，才能開始下一個匯入/)).toBeInTheDocument()

  Object.assign(latest(), { status: 'running', phase: 'validating', processed_rows: 5000 })
  await title('正在檢查檔案')
  expect(screen.getByText(/已檢查 5,000 列/)).toBeInTheDocument()
  expect(screen.queryByRole('progressbar')).not.toBeInTheDocument()

  Object.assign(latest(), { phase: 'writing', processed_rows: 4210, total_rows: 10_000 })
  await title('正在寫入座位')
  expect(screen.getByRole('progressbar', { name: '寫入進度' })).toHaveAttribute('aria-valuenow', '42')
  expect(screen.getByText('4,210／10,000 列')).toBeInTheDocument()

  // 由其他 worker 接手時從頭計算
  Object.assign(latest(), { processed_rows: 100 })
  await screen.findByText('100／10,000 列')

  imports.finish(latest(), { status: 'succeeded', processed_rows: 10_000, imported_count: 10_000 })
  await title('匯入完成')
  expect(within(section).getByText('10,000')).toBeInTheDocument()
  expect(picker()).not.toBeNull()
  // 已匯入的檔案不留在表單中
  expect(button('開始匯入')).toBeDisabled()
  const count = lists()
  await delay(1500)
  expect(lists()).toBe(count)
})

test('暫時無法取得進度時保留已顯示的內容，恢復後繼續更新', async () => {
  const { add, imports } = startDraft()
  const job = add({ status: 'running', phase: 'writing', total_rows: 100, processed_rows: 30 })
  await openManager()
  await screen.findByText('30／100 列')

  let isDown = true
  server.use(
    http.get(api('/events/:id/imports'), () =>
      isDown ? errorResponse(503, 'service_unavailable') : undefined,
    ),
  )
  await waitFor(() => expect(screen.getByText('系統暫時無法使用')).toBeInTheDocument(), {
    timeout: 9000,
  })
  expect(screen.getByText('30／100 列')).toBeInTheDocument()
  isDown = false
  imports.finish(job, { status: 'succeeded', imported_count: 100 })
  await title('匯入完成')
  expect(screen.queryByText('系統暫時無法使用')).not.toBeInTheDocument()
}, 20_000)

test.each([
  [403, 'forbidden'],
  [404, 'not_found'],
])('失去權限或活動已刪除（%i）時停止查詢', async (status, code) => {
  const { add } = startDraft()
  add({ status: 'running', phase: 'validating' })
  await openManager()
  await title('正在檢查檔案')
  let count = 0
  server.use(
    http.get(api('/events/:id/imports'), () => {
      count += 1
      return errorResponse(status, code)
    }),
  )
  await waitFor(() => expect(count).toBe(1), { timeout: 3000 })
  await delay(2500)
  expect(count).toBe(1)
})

test('一開始就無法取得紀錄時自動再試，期間仍可匯入', async () => {
  const { add } = startDraft()
  add({ status: 'running', phase: 'validating' })
  let isDown = true
  server.use(
    http.get(api('/events/:id/imports'), () =>
      isDown ? errorResponse(503, 'service_unavailable') : undefined,
    ),
  )
  renderApp('/events/2/manage')
  await waitFor(() => expect(screen.getByText('無法取得匯入紀錄')).toBeInTheDocument(), {
    timeout: 9000,
  })
  expect(picker()).not.toBeNull()
  isDown = false
  await waitFor(() => title('正在檢查檔案'), { timeout: 7000 })
  expect(screen.queryByText('無法取得匯入紀錄')).not.toBeInTheDocument()
}, 20_000)

test('重新進入頁面時，顯示其他人開始且仍在進行的匯入', async () => {
  const { add, imports } = startDraft('admin')
  const job = add({ file_name: 'owner.csv' })
  await openManager()
  expect(within(await result('owner.csv')).getByText('等待匯入')).toBeInTheDocument()
  imports.finish(job, { status: 'succeeded', imported_count: 7, total_rows: 7 })
  await title('匯入完成')
})

// ---- 結果 ----

test('有錯誤列而失敗：顯示錯誤原因、說明與完整報告的連結，沒有寫入座位', async () => {
  const { imports, latest, mock } = startDraft()
  const { user } = await openManager()
  await upload(user, fileOf(BAD))
  await result()
  imports.run(latest())
  await title('匯入失敗，沒有寫入任何座位')
  expect(await screen.findByRole('row', { name: '3 區域不存在 區域 Z 不屬於此活動' })).toBeInTheDocument()
  expect(screen.getByRole('row', { name: '4 缺少欄位 缺少 row_label' })).toBeInTheDocument()
  expect(screen.getByText(/共 2 列。列號為檔案中的行號/)).toBeInTheDocument()
  const link = screen.getByRole('link', { name: '下載完整錯誤報告（CSV）' })
  expect(link).toHaveAttribute('href', expect.stringMatching(/\/api\/v1\/events\/2\/imports\/1\/errors\.csv$/))
  expect(link).toHaveAttribute('download')
  expect(mock.findEvent(2).seats).toHaveLength(4)
})

test('略過有錯誤的列：寫入其餘座位', async () => {
  const { imports, latest, mock } = startDraft()
  const { user } = await openManager()
  await upload(user, fileOf(BAD), '略過有錯誤的列')
  await result()
  expect(latest().mode).toBe('skip_invalid')
  imports.run(latest())
  await title('匯入完成，略過 2 列')
  expect(await screen.findByText('區域 Z 不屬於此活動')).toBeInTheDocument()
  expect(mock.findEvent(2).seats).toHaveLength(5)
})

test('超過 100 筆錯誤時說明只顯示一部分；檔案無法解析時沒有報告', async () => {
  const { add, imports } = startDraft()
  const errors = Array.from(
    { length: 100 },
    (_, i): ImportRowError => ({ row: i + 1, reason: 'existing_seat', message: '座位已存在' }),
  )
  const job = add({ file_name: 'seats.json' })
  imports.finish(job, {
    status: 'failed',
    failure_reason: 'invalid_rows',
    total_rows: 5000,
    error_count: 2500,
    errors,
  })
  imports.finish(add({ file_name: 'big5.csv' }), { status: 'failed', failure_reason: 'invalid_file' })
  const { user } = await openManager()
  await title('無法讀取檔案')
  expect(screen.queryByRole('link', { name: /錯誤報告/ })).not.toBeInTheDocument()
  // 沒有檢查各列，不可顯示為 0
  expect(screen.getByRole('row', { name: /^big5\.csv 全部成功才寫入 失敗 0 —/ })).toBeInTheDocument()

  await user.click(screen.getByRole('button', { name: /^查看 seats\.json，/ }))
  expect(await screen.findByText(/共 2,500 列，這裡依列號顯示前 100 筆.*列號為資料的順序/)).toBeInTheDocument()
})

test('無法取得錯誤列時可重試，仍可下載報告', async () => {
  const { add, imports } = startDraft()
  imports.finish(add(), {
    status: 'failed',
    failure_reason: 'invalid_rows',
    total_rows: 3,
    error_count: 1,
    errors: [{ row: 2, reason: 'new_reason' as never, message: '新的原因' }],
  })
  let isDown = true
  server.use(
    http.get(api('/events/:id/imports/:importId'), () =>
      isDown ? errorResponse(503, 'service_unavailable') : undefined,
    ),
  )
  const { user } = await openManager()
  const retry = await screen.findByRole('button', named('重新取得錯誤列'), { timeout: 9000 })
  expect(screen.getByRole('link', { name: '下載完整錯誤報告（CSV）' })).toBeInTheDocument()
  isDown = false
  await user.click(retry)
  expect(await screen.findByRole('row', { name: '2 其他（new_reason） 新的原因' })).toBeInTheDocument()
}, 20_000)

test('檔名含有特殊字元時照原樣顯示', async () => {
  const { imports } = startDraft()
  const name = `${'很長的檔名'.repeat(20)} & <b>x ;%.CSV`
  const { user } = await openManager()
  await upload(user, fileOf(GOOD, name))
  expect(within(await result(name)).getByText(name)).toBeInTheDocument()
  expect(imports.jobs[0]?.file_name).toBe(name)
})

// ---- 相同的檔案 ----

test('相同檔案與模式：顯示先前的結果，不重複執行', async () => {
  const { imports, latest } = startDraft()
  const { user } = await openManager()
  await upload(user)
  await result()
  imports.run(latest())
  await title('匯入完成')
  expect(screen.queryByText(/沒有重複執行/)).not.toBeInTheDocument()

  await upload(user)
  expect(await screen.findByText('這個檔案先前已經匯入，沒有重複執行')).toBeInTheDocument()
  expect(screen.getByText('相同的檔案與模式只會執行一次，以下是先前的結果。')).toBeInTheDocument()
  // 只顯示一份結果，紀錄也沒有增加
  expect(screen.getAllByRole('region', { name: '匯入結果：seats.csv' })).toHaveLength(1)
  expect(screen.getAllByRole('button', { name: /^查看 / })).toHaveLength(1)
  expect(imports.jobs).toHaveLength(1)
})

test('相同檔案、不同模式且已寫入：說明先前使用的模式', async () => {
  const { imports, latest } = startDraft()
  const { user } = await openManager()
  await upload(user)
  await result()
  imports.run(latest())
  await title('匯入完成')
  await upload(user, fileOf(), '略過有錯誤的列')
  expect(
    await screen.findByText(
      '以下是先前的結果。當時使用「全部成功才寫入」，與這次選擇的「略過有錯誤的列」不同。',
    ),
  ).toBeInTheDocument()
})

test('相同檔案先前失敗：相同模式得到先前的失敗，改變模式後重新執行', async () => {
  const { imports, latest } = startDraft()
  const { user } = await openManager()
  await upload(user, fileOf(BAD))
  await result()
  imports.run(latest())
  await title('匯入失敗，沒有寫入任何座位')
  await upload(user, fileOf(BAD))
  await screen.findByText('這個檔案先前已經匯入，沒有重複執行')
  expect(screen.getByRole('heading', { name: '匯入失敗，沒有寫入任何座位' })).toBeInTheDocument()

  await upload(user, fileOf(BAD), '略過有錯誤的列')
  await title('等待匯入')
  expect(screen.queryByText(/沒有重複執行/)).not.toBeInTheDocument()
  expect(imports.jobs).toHaveLength(2)
})

test('先前因系統錯誤而失敗的檔案會重新執行', async () => {
  const { imports, latest } = startDraft()
  const { user } = await openManager()
  await upload(user)
  await result()
  imports.finish(latest(), { status: 'failed', failure_reason: 'internal_error' })
  await title('系統發生錯誤，匯入沒有完成')
  await upload(user)
  await title('等待匯入')
  expect(imports.jobs).toHaveLength(2)
})

test('活動已由他人發布時重送相同檔案：顯示先前的結果，並改為不可匯入', async () => {
  const { imports, latest, mock } = startDraft()
  const { user } = await openManager()
  await upload(user)
  await result()
  imports.run(latest())
  await title('匯入完成')
  await pick(user, fileOf())
  mock.publishEvent(MOCK_USERS.admin, 2, 1)
  await user.click(button('開始匯入'))
  expect(await screen.findByText('這個檔案先前已經匯入，沒有重複執行')).toBeInTheDocument()
  expect(await screen.findByText('活動已發布，不能再匯入座位。')).toBeInTheDocument()
  expect(picker()).toBeNull()
  expect(imports.jobs).toHaveLength(1)
})

test('相同檔案正由其他人匯入：顯示該匯入的進度，模式以既有的為準', async () => {
  const { add, imports } = startDraft()
  const { user } = await openManager()
  await pick(user, fileOf())
  await user.click(screen.getByRole('radio', { name: /^略過有錯誤的列/ }))
  const job = add({ file: { format: 'csv', content: GOOD }, status: 'running', phase: 'validating' } as never)
  await user.click(button('開始匯入'))
  expect(await screen.findByText('這個檔案已經在匯入，沒有重複執行')).toBeInTheDocument()
  expect(
    screen.getByText('以下是目前的進度。使用「全部成功才寫入」，與這次選擇的「略過有錯誤的列」不同。'),
  ).toBeInTheDocument()
  imports.run(job)
  await title('匯入完成')
})

// ---- 上傳失敗 ----

test('已有其他匯入時說明這次沒有開始，結束後可用相同的檔案再試', async () => {
  const { add, imports } = startDraft()
  const { user } = await openManager()
  await pick(user, fileOf())
  const other = add({ file_name: 'admin.csv' })
  await user.click(button('開始匯入'))
  expect(await screen.findByText('已有另一個匯入，這次沒有開始')).toBeInTheDocument()
  expect(await result('admin.csv')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '再試一次' })).not.toBeInTheDocument()
  imports.finish(other, { status: 'succeeded', imported_count: 1 })
  await user.click(await screen.findByRole('button', { name: '再試一次' }))
  await result()
  expect(imports.jobs).toHaveLength(2)
})

test.each([
  [413, 'file_too_large', '檔案超過 20MB'],
  [429, 'too_many_uploads', '目前同時上傳的檔案過多'],
  [404, 'not_found', '找不到這場活動'],
  [503, 'service_unavailable', '系統暫時無法使用'],
  [500, 'internal_error', '檔案可能已經收到。以相同的檔案再試一次即可確認，不會重複匯入。'],
])('後端回覆 %i %s 時說明原因，並保留檔案', async (status, code, text) => {
  startDraft()
  const { user } = await openManager()
  server.use(http.post(api('/events/:id/imports'), () => errorResponse(status, code)))
  await upload(user)
  expect(await screen.findByText(text)).toBeInTheDocument()
  expect(button('開始匯入')).toBeEnabled()
})

test('同時上傳的檔案過多時可再試一次', async () => {
  const { imports } = startDraft()
  const { user } = await openManager()
  server.use(
    http.post(api('/events/:id/imports'), () => errorResponse(429, 'too_many_uploads'), { once: true }),
  )
  await upload(user)
  await user.click(await screen.findByRole('button', { name: '再試一次' }))
  await result()
  expect(screen.queryByText('目前同時上傳的檔案過多')).not.toBeInTheDocument()
  expect(imports.jobs).toHaveLength(1)
})

test('選擇新的檔案後，不再顯示先前的上傳錯誤', async () => {
  startDraft()
  const { user } = await openManager()
  server.use(http.post(api('/events/:id/imports'), () => errorResponse(429, 'too_many_uploads')))
  await upload(user)
  await screen.findByText('目前同時上傳的檔案過多')
  await pick(user, fileOf(BAD, 'other.csv'))
  expect(screen.queryByText('目前同時上傳的檔案過多')).not.toBeInTheDocument()
})

test('上傳失敗後活動已發布：只說明不能再匯入', async () => {
  const { mock } = startDraft()
  const { user, queryClient } = await openManager()
  server.use(http.post(api('/events/:id/imports'), () => errorResponse(503, 'service_unavailable')))
  await upload(user)
  await screen.findByText(/檔案可能已經收到/)
  mock.publishEvent(MOCK_USERS.admin, 2, 1)
  await act(() => queryClient.invalidateQueries())
  expect(await screen.findByText('活動已發布，不能再匯入座位。')).toBeInTheDocument()
  expect(screen.queryByText(/檔案可能已經收到/)).not.toBeInTheDocument()
})

test('Gateway 以 HTML 回覆 413 時，仍說明是檔案過大', async () => {
  startDraft()
  const { user } = await openManager()
  server.use(
    http.post(api('/events/:id/imports'), () =>
      HttpResponse.html('<h1>413 Request Entity Too Large</h1>', { status: 413 }),
    ),
  )
  await upload(user)
  expect(await screen.findByText('檔案超過 20MB')).toBeInTheDocument()
})

test('後端拒絕檔名時顯示後端的說明', async () => {
  startDraft()
  const { user } = await openManager()
  await upload(user, fileOf(GOOD, `${'a'.repeat(300)}.csv`))
  expect(
    await screen.findByText('檔名不可包含控制字元，且最多 255 個字元。'),
  ).toBeInTheDocument()
})

test('上傳期間活動已由他人發布：說明原因，改為不可匯入', async () => {
  const { mock, imports } = startDraft('user')
  const { user } = await openManager()
  await pick(user, fileOf())
  mock.publishEvent(MOCK_USERS.admin, 2, 1)
  await user.click(button('開始匯入'))
  await screen.findByText('活動已發布，無法再修改')
  await waitFor(() => expect(picker()).toBeNull())
  // 活動更新後仍保留說明，否則使用者不知道剛才的檔案沒有匯入
  expect(screen.getByText('活動已發布，無法再修改')).toBeInTheDocument()
  expect(screen.getByText('活動已發布，不能再匯入座位。')).toBeInTheDocument()
  expect(imports.jobs).toHaveLength(0)
})

test('被改為 Viewer 後上傳，顯示沒有權限', async () => {
  const { auth } = startDraft()
  const { user } = await openManager()
  await pick(user, fileOf())
  auth.current = { ...OWNER, role: 'viewer' }
  await user.click(button('開始匯入'))
  await waitFor(() => expect(screen.queryByRole('heading', { name: '座位匯入' })).not.toBeInTheDocument())
  expect(screen.getByText(/沒有權限/)).toBeInTheDocument()
})

test('選擇後檔案已被修改時不上傳，請使用者重新選擇', async () => {
  const { imports } = startDraft()
  const { user } = await openManager()
  const file = fileOf()
  vi.spyOn(file, 'slice').mockReturnValue({
    arrayBuffer: () => Promise.reject(new DOMException('', 'NotReadableError')),
  } as Blob)
  await upload(user, file)
  expect(await screen.findByText(/檔案已被修改、移動或刪除/)).toBeInTheDocument()
  expect(button('開始匯入')).toBeDisabled()
  expect(imports.jobs).toHaveLength(0)
})

/** 後端已建立 job，但回應沒有送達。 */
function loseResponse({ imports }: ReturnType<typeof startDraft>, respond: () => Promise<Response>) {
  server.use(
    http.post(
      api('/events/:id/imports'),
      () => {
        imports.addJob({ event_id: 2, file: { format: 'csv', content: GOOD } })
        return respond() as Promise<HttpResponse<null>>
      },
      { once: true },
    ),
  )
}

test('沒有收到回應但已建立匯入時，顯示進度，匯入中即可重送確認', async () => {
  const started = startDraft()
  const { user } = await openManager()
  loseResponse(started, () => Promise.resolve(HttpResponse.error()))
  await upload(user)
  expect(await screen.findByText(/檔案可能已經收到/)).toBeInTheDocument()
  await title('等待匯入')
  await user.click(screen.getByRole('button', { name: '再試一次' }))
  expect(await screen.findByText('這個檔案已經在匯入，沒有重複執行')).toBeInTheDocument()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  expect(started.imports.jobs).toHaveLength(1)
})

test.each([
  ['開啟頁面後', false],
  ['上傳期間', true],
])('沒有建立匯入，而其他人在%s匯入同名的檔案時，不視為這次的結果', async (_, isDuring) => {
  const { add, imports } = startDraft()
  const { user } = await openManager()
  const addOther = () => imports.finish(add(), { status: 'succeeded', imported_count: 200 })
  if (!isDuring) addOther()
  server.use(
    http.post(
      api('/events/:id/imports'),
      () => {
        if (isDuring) addOther()
        return HttpResponse.error()
      },
      { once: true },
    ),
  )
  await upload(user)
  expect(await screen.findByText(/檔案可能已經收到/)).toBeInTheDocument()
  await result()
  // 仍保留檔案與錯誤，重送後才是自己的匯入
  expect(screen.getByRole('button', { name: '移除檔案' })).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: '再試一次' }))
  await title('等待匯入')
  expect(imports.jobs).toHaveLength(2)
})

test('上傳逾時且無法確認結果時，重送相同檔案得到已建立的匯入', async () => {
  const started = startDraft()
  const { user } = await openManager()
  // 只控制上傳的時間上限
  const limit = new AbortController()
  const { timeout } = AbortSignal
  const spy = vi
    .spyOn(AbortSignal, 'timeout')
    .mockImplementation((ms) => (ms === uploadTimeout(GOOD.length) ? limit.signal : timeout(ms)))
  onTestFinished(() => spy.mockRestore())
  let isDown = true
  server.use(
    http.get(api('/events/:id/imports'), () => (isDown ? HttpResponse.error() : undefined)),
  )
  loseResponse(started, async () => {
    await delay('infinite')
    return HttpResponse.error()
  })
  await upload(user)
  expect(await screen.findByText('上傳完成前請不要離開此頁。')).toBeInTheDocument()
  await waitFor(() => expect(started.imports.jobs).toHaveLength(1))
  act(() => limit.abort(new DOMException('', 'TimeoutError')))
  expect(await screen.findByText(/檔案可能已經收到/)).toBeInTheDocument()

  spy.mockRestore()
  isDown = false
  const [retry] = screen.getAllByRole('button', { name: '再試一次' })
  if (retry) await user.click(retry)
  await result()
  await title('等待匯入')
  expect(started.imports.jobs).toHaveLength(1)
}, 20_000)

test('重送後得到的匯入因系統錯誤而失敗時，不說明為先前已匯入', async () => {
  const { imports, latest } = startDraft()
  const { user } = await openManager()
  server.use(
    http.post(
      api('/events/:id/imports'),
      () => {
        imports.addJob({ event_id: 2, file: { format: 'csv', content: GOOD } })
        return HttpResponse.error()
      },
      { once: true },
    ),
  )
  await upload(user)
  await screen.findByText(/檔案可能已經收到/)
  await title('等待匯入')
  await user.click(button('再試一次'))
  await screen.findByText('這個檔案已經在匯入，沒有重複執行')
  imports.finish(latest(), { status: 'failed', failure_reason: 'internal_error' })
  await title('系統發生錯誤，匯入沒有完成')
  // 此時可以重新上傳相同的檔案（I15）
  expect(screen.getByText(/請重新上傳相同的檔案/)).toBeInTheDocument()
  expect(screen.queryByText(/沒有重複執行/)).not.toBeInTheDocument()
})

test('快速連點只上傳一次', async () => {
  startDraft()
  const { user } = await openManager()
  let count = 0
  server.use(
    http.post(api('/events/:id/imports'), () => {
      count += 1
      return undefined
    }),
  )
  await pick(user, fileOf())
  const start = button('開始匯入')
  act(() => {
    start.click()
    start.click()
  })
  await result()
  expect(count).toBe(1)
})

/** 上傳會停在途中，直到呼叫回傳的函式。 */
function holdUpload() {
  let release = () => {}
  const held = new Promise<void>((resolve) => (release = resolve))
  server.use(http.post(api('/events/:id/imports'), () => held.then(() => undefined)))
  return () => release()
}

test('上傳期間在其他欄位輸入時，完成後不移走 focus', async () => {
  startDraft()
  const { user } = await openManager()
  const release = holdUpload()
  await upload(user)
  const venue = screen.getByRole('textbox', { name: '場地' })
  await user.clear(venue)
  await user.type(venue, '一樓')
  release()
  await result()
  await waitFor(() => expect(picker()).toBeNull())
  await user.keyboard('大廳')
  expect(venue).toHaveFocus()
  expect(venue).toHaveValue('一樓大廳')
})

test('上傳期間得知其他匯入時，仍顯示上傳中的表單', async () => {
  const { add } = startDraft()
  const { user, queryClient } = await openManager()
  holdUpload()
  await upload(user)
  add({ file_name: 'admin.csv' })
  await act(() => queryClient.invalidateQueries({ queryKey: ['imports', 2] }))
  await result('admin.csv')
  expect(screen.getByText('上傳完成前請不要離開此頁。')).toBeInTheDocument()
})

// ---- 離開頁面 ----

test('上傳中重新整理或關閉分頁時由瀏覽器詢問，結束後不再詢問', async () => {
  startDraft()
  const { user } = await openManager()
  const release = holdUpload()
  const isAsked = () => !window.dispatchEvent(new Event('beforeunload', { cancelable: true }))
  expect(isAsked()).toBe(false)
  await upload(user)
  await waitFor(() => expect(isAsked()).toBe(true))
  release()
  await result()
  await waitFor(() => expect(isAsked()).toBe(false))
})

test('上傳中離開頁面須先確認，離開後中斷上傳', async () => {
  startDraft()
  const { user, currentPath } = await openManager()
  let signal: AbortSignal | undefined
  server.use(
    http.post(api('/events/:id/imports'), async ({ request }) => {
      signal = request.signal
      await delay('infinite')
    }),
  )
  await upload(user)
  await waitFor(() => expect(signal).toBeDefined())
  await user.click(screen.getByRole('link', { name: /返回/ }))
  expect(await screen.findByText(/座位檔案還在上傳/)).toBeInTheDocument()
  await user.click(button('留在此頁'))
  expect(currentPath()).toBe('/events/2/manage')
  expect(signal?.aborted).toBe(false)
  await user.click(screen.getByRole('link', { name: /返回/ }))
  await user.click(await screen.findByRole('button', { name: '中斷並離開' }))
  await waitFor(() => expect(currentPath()).not.toContain('/manage'))
  await waitFor(() => expect(signal?.aborted).toBe(true))
})

test('匯入進行中可直接離開頁面', async () => {
  const { add } = startDraft()
  add({ status: 'running', phase: 'validating' })
  const { user, currentPath } = await openManager()
  await title('正在檢查檔案')
  await user.click(screen.getByRole('link', { name: /返回/ }))
  await waitFor(() => expect(currentPath()).not.toContain('/manage'))
})

// ---- 紀錄 ----

test('紀錄可載入更多，查看後顯示該次的結果', async () => {
  const { add, imports } = startDraft()
  for (let i = 1; i <= 22; i++) {
    imports.finish(add({ file_name: `f${i}.csv` }), { status: 'succeeded', imported_count: i, total_rows: i })
  }
  const { user } = await openManager()
  await result('f22.csv')
  const views = () => screen.getAllByText('查看')
  expect(views()).toHaveLength(20)
  await user.click(screen.getByText('載入更多'))
  await waitFor(() => expect(views()).toHaveLength(22))
  expect(screen.queryByText('載入更多')).not.toBeInTheDocument()

  await user.click(screen.getByLabelText(/^查看 f3\.csv，/))
  const section = await result('f3.csv')
  expect(section).toHaveFocus()
  expect(within(section).getByText('3')).toBeInTheDocument()
  expect(screen.queryByRole('region', { name: '匯入結果：f22.csv' })).not.toBeInTheDocument()
})

test('查看先前的結果時，其他人開始的匯入仍會顯示', async () => {
  const { add, imports } = startDraft()
  imports.finish(add({ file_name: 'old.csv' }), { status: 'succeeded', imported_count: 1 })
  const { user, queryClient } = await openManager()
  await user.click(await screen.findByRole('button', { name: /^查看 old\.csv，/ }))
  add({ file_name: 'new.csv' })
  await act(() => queryClient.invalidateQueries({ queryKey: ['imports', 2] }))
  await result('new.csv')
  expect(await result('old.csv')).toBeInTheDocument()
})

test('已發布：不可匯入，仍可查看紀錄', async () => {
  const { add, imports } = startDraft('user', { status: 'published' })
  imports.finish(add(), { status: 'failed', failure_reason: 'too_many_rows' })
  const { user } = await openManager()
  expect(screen.getByText('活動已發布，不能再匯入座位。')).toBeInTheDocument()
  expect(picker()).toBeNull()
  expect(screen.queryByRole('region', { name: /^匯入結果/ })).not.toBeInTheDocument()
  await user.click(await screen.findByRole('button', { name: /^查看 seats\.csv，/ }))
  expect(within(await result()).getByText('沒有寫入任何座位。')).toBeInTheDocument()
})

test('已發布且沒有紀錄時說明沒有紀錄', async () => {
  startDraft('user', { status: 'published' })
  await openManager()
  expect(await screen.findByText('還沒有匯入紀錄')).toBeInTheDocument()
})

test('Viewer 無法開啟管理頁，不查詢匯入', async () => {
  startDraft('viewer', { created_by: MOCK_USERS.viewer.id })
  const lists = listRequests()
  renderApp('/events/2/manage')
  expect(await screen.findByText(/沒有權限/)).toBeInTheDocument()
  expect(lists()).toBe(0)
})

// ---- 與活動的關係 ----

test('輪詢得知匯入完成後，重新取得座位配置，發布視窗顯示新的座位數', async () => {
  const { add, imports } = startDraft()
  const { user } = await openManager()
  await user.click(button('發布活動'))
  const dialog = within(await screen.findByRole('dialog'))
  expect(await dialog.findByText('目前共 4 個座位：A 區 4。')).toBeInTheDocument()

  // 視窗開啟期間由其他人匯入
  const job = add({ file: { format: 'csv', content: GOOD } } as never)
  await user.click(dialog.getByRole('button', { name: '發布活動' }))
  await dialog.findByText('座位匯入進行中')
  await waitFor(() => expect(screen.getByText('等待匯入')).toBeInTheDocument())
  imports.run(job)
  expect(await dialog.findByText('目前共 6 個座位：A 區 4、B 區 2。')).toBeInTheDocument()
})

test('匯入失敗時不重新取得座位配置', async () => {
  const { add, imports } = startDraft()
  const sent = recordRequests('GET')
  const job = add()
  await openManager()
  await title('等待匯入')
  imports.finish(job, { status: 'failed', failure_reason: 'invalid_file' })
  await title('無法讀取檔案')
  expect(sent.filter(({ path }) => path.endsWith('/seats'))).toHaveLength(0)
})

test.each(['發布活動', '刪除活動'] as const)('%s時正在匯入，可前往查看進度', async (name) => {
  const { add } = startDraft()
  const { user } = await openManager()
  await user.click(button(name))
  const dialog = within(await screen.findByRole('dialog'))
  const confirm = dialog.getByRole('button', { name })
  await waitFor(() => expect(confirm).toBeEnabled())
  add()
  await user.click(confirm)
  await user.click(await dialog.findByRole('button', { name: '查看匯入進度' }))
  await waitFor(() => expect(screen.getByRole('heading', { name: '座位匯入' })).toHaveFocus())
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  // 開始匯入的是其他人，因此須重新查詢才看得到
  await title('等待匯入')
})

test('修改區域時正在匯入，可前往查看進度，並保留輸入', async () => {
  const { add } = startDraft()
  const { user } = await openManager()
  await user.click(button('新增區域'))
  await user.type(screen.getByRole('textbox', { name: '第 3 個區域的代碼' }), 'C')
  await user.type(screen.getByRole('spinbutton', { name: '第 3 個區域的票價' }), '100')
  add()
  await user.click(button('儲存變更'))
  await user.click(await screen.findByRole('button', { name: '查看匯入進度' }))
  expect(screen.getByRole('heading', { name: '座位匯入' })).toHaveFocus()
  await title('等待匯入')
  expect(screen.getByRole('textbox', { name: '第 3 個區域的代碼' })).toHaveValue('C')
})

test('沒有座位而無法發布時，可前往匯入', async () => {
  startDraft()
  const { user } = await openManager()
  server.use(http.post(api('/events/:id/publish'), () => errorResponse(409, 'event_has_no_seats')))
  await user.click(button('發布活動'))
  const dialog = within(await screen.findByRole('dialog'))
  await waitFor(() => expect(dialog.getByRole('button', { name: '發布活動' })).toBeEnabled())
  await user.click(dialog.getByRole('button', { name: '發布活動' }))
  await user.click(await dialog.findByRole('button', { name: '匯入座位' }))
  await waitFor(() => expect(screen.getByRole('heading', { name: '座位匯入' })).toHaveFocus())
})

test('售票期間已過而無法發布時，可前往修改售票時間', async () => {
  startDraft()
  const { user } = await openManager()
  server.use(http.post(api('/events/:id/publish'), () => errorResponse(409, 'sale_period_ended')))
  await user.click(button('發布活動'))
  const dialog = within(await screen.findByRole('dialog'))
  await waitFor(() => expect(dialog.getByRole('button', { name: '發布活動' })).toBeEnabled())
  await user.click(dialog.getByRole('button', { name: '發布活動' }))
  await user.click(await dialog.findByRole('button', { name: '修改售票時間' }))
  await waitFor(() => expect(screen.getByRole('textbox', { name: '售票結束時間' })).toHaveFocus())
})
