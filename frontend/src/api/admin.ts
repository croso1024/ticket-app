import { request } from './client'
import type { CursorPage, LogEntry, ManagedUser, Role } from './types'

export interface UserFilter {
  q?: string
  role?: Role
  is_active?: boolean
}

export const listUsers = (filter: UserFilter, cursor?: string, signal?: AbortSignal) =>
  request<CursorPage<ManagedUser>>('GET', '/admin/users', { query: { ...filter, cursor }, signal })

/** 只包含要修改的欄位，避免覆蓋其他 Admin 同時進行的修改。 */
export type UserChanges = Partial<Pick<ManagedUser, 'role' | 'is_active'>>

export const updateUser = (id: number, changes: UserChanges) =>
  request<ManagedUser>('PATCH', `/admin/users/${id}`, { body: changes })

export const listLogs = (requestId: string, cursor?: string, signal?: AbortSignal) =>
  request<CursorPage<LogEntry>>('GET', '/admin/logs', {
    query: { request_id: requestId, cursor },
    signal,
  })
