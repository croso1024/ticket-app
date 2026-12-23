import { expect, test } from 'vitest'

import type { Role } from '@/api/types'

import { canExportReports, canManageEvent } from './session'

const CREATOR = 7
const userOf = (role: Role, id: number) => ({ id, role, email: 'a@example.com' })

// 與後端的規則相同：docs/API.md「授權的判斷順序」與「報表」
test.each<[Role, number, manage: boolean, draft: boolean, published: boolean]>([
  ['admin', 1, true, true, true],
  ['user', CREATOR, true, true, true],
  ['user', 8, false, false, false],
  ['viewer', 9, false, false, true],
  // 建立者被改為 Viewer
  ['viewer', CREATOR, false, false, true],
])('%s（編號 %i）可管理：%s，可匯出草稿：%s，可匯出已發布：%s', (role, id, manage, draft, published) => {
  const user = userOf(role, id)
  const event = { created_by: CREATOR }
  expect(canManageEvent(user, event)).toBe(manage)
  expect(canExportReports(user, { ...event, status: 'draft' })).toBe(draft)
  expect(canExportReports(user, { ...event, status: 'published' })).toBe(published)
})
