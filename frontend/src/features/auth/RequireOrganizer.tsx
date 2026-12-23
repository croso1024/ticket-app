import { Outlet } from 'react-router'

import { ApiError } from '@/api/errors'
import { PageError } from '@/shared/PageState'

import { canCreateEvent, useUser } from './session'

/** 建立與管理活動的頁面。Viewer 不送出一定會被拒絕的請求；是否為建立者由管理頁判斷。 */
export function RequireOrganizer() {
  return canCreateEvent(useUser()) ? <Outlet /> : <PageError error={new ApiError('forbidden')} />
}
