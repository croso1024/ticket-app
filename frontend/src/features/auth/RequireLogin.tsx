import { Button } from 'antd'
import { Navigate, Outlet, useLocation } from 'react-router'

import { PageLoading, PageMessage } from '@/shared/PageState'
import { ErrorNotice } from '@/shared/errors/NoticeBox'
import { loginPath } from '@/shared/navigation'

import { UserProvider, useSession } from './session'

export function RequireLogin() {
  const session = useSession()
  const { pathname, search } = useLocation()

  // 背景重新確認失敗時沿用原本的結果，不中斷使用者的操作
  if (session.data === undefined) {
    if (session.isPending) return <PageLoading />
    return (
      <PageMessage>
        <ErrorNotice error={session.error} />
        <Button onClick={() => void session.refetch()} loading={session.isFetching}>
          再試一次
        </Button>
      </PageMessage>
    )
  }
  if (session.data === null) return <Navigate to={loginPath(pathname + search)} replace />
  return (
    // 使用者改變時重新建立整個頁面，不保留前一位使用者的畫面
    <UserProvider key={session.data.id} value={session.data}>
      <Outlet />
    </UserProvider>
  )
}
