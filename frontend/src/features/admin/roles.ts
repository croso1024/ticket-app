import type { Role } from '@/api/types'

export const ROLES: readonly Role[] = ['admin', 'user', 'viewer']

export const ROLE_NAMES: Record<Role, string> = { admin: 'Admin', user: 'User', viewer: 'Viewer' }

export const ROLE_DESCRIPTIONS: Record<Role, string> = {
  admin: '管理所有活動、訂單與使用者，並查看監控',
  user: '購票，並管理自己建立的活動',
  viewer: '只能瀏覽活動、座位與報表',
}
