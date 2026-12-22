import { Outlet } from 'react-router'

import { ApiError } from '@/api/errors'
import { PageError } from '@/shared/PageState'

import { canBuy, useUser } from './session'

/** 訂單相關的頁面。Viewer 不送出一定會被拒絕的請求。 */
export function RequireBuyer() {
  return canBuy(useUser()) ? <Outlet /> : <PageError error={new ApiError('forbidden')} />
}
