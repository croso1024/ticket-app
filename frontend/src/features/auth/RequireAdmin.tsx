import { Outlet } from 'react-router'

import { ApiError } from '@/api/errors'
import { PageError } from '@/shared/PageState'

import { isAdmin, useUser } from './session'

/** 監控與系統管理的頁面。其他角色不送出一定會被拒絕的請求。 */
export function RequireAdmin() {
  return isAdmin(useUser()) ? <Outlet /> : <PageError error={new ApiError('forbidden')} />
}
