import { noop } from '@tanstack/react-query'
import { App, Button } from 'antd'
import { useRef } from 'react'
import { Link, NavLink, Outlet, useMatch } from 'react-router'

import { canBuy, isAdmin, useLogOut, useUser } from '@/features/auth/session'
import { useLoadedOrder } from '@/features/orders/queries'
import { describeError } from '@/shared/errors/messages'
import { ConfirmLeaveContext, type ConfirmLeave } from '@/shared/leaveConfirm'
import { parseId } from '@/shared/useIdParam'

import styles from './Layout.module.css'

export function Layout() {
  const user = useUser()
  const { message } = App.useApp()
  const logOut = useLogOut()
  const confirmLeave = useRef<ConfirmLeave>(null)

  const leave = () =>
    logOut.mutateAsync(undefined, {
      onError: (error) => void message.error(`登出失敗：${describeError(error).title}`),
    })

  return (
    <ConfirmLeaveContext value={confirmLeave}>
      <header className={styles.header}>
        <strong className={styles.brand}>搶票平台</strong>
        <nav className={styles.nav}>
          {isAdmin(user) && <NavLink to="/admin/monitor">監控</NavLink>}
          <NavLink to="/events">活動</NavLink>
          {canBuy(user) && !isAdmin(user) && <NavLink to="/orders">我的訂單</NavLink>}
          {isAdmin(user) && (
            <>
              <AdminOrderLinks />
              <NavLink to="/admin/users">使用者</NavLink>
              <NavLink to="/admin/logs">日誌查詢</NavLink>
            </>
          )}
        </nav>
        <span className={styles.user}>{user.email}</span>
        <Button
          type="text"
          className={styles.logOut}
          loading={logOut.isPending}
          onClick={() => {
            if (confirmLeave.current) confirmLeave.current(leave)
            else leave().catch(noop)
          }}
        >
          登出
        </Button>
      </header>
      <Outlet />
    </ConfirmLeaveContext>
  )
}

/** 單一訂單的網址相同，因此由購買人決定屬於哪一個頁面。取得訂單之前都不反白。 */
function AdminOrderLinks() {
  const user = useUser()
  const isAdminList = useMatch('/admin/orders') !== null
  const isMyList = useMatch('/orders') !== null
  const orderId = useMatch('/orders/:orderId')?.params.orderId
  const order = useLoadedOrder(parseId(orderId ?? ''))
  const isOwn = order?.user.id === user.id
  const current = (isCurrent: boolean) => (isCurrent ? 'page' : undefined)
  return (
    <>
      <Link to="/orders" aria-current={current(isMyList || isOwn)}>
        我的訂單
      </Link>
      <Link to="/admin/orders" aria-current={current(isAdminList || (order !== undefined && !isOwn))}>
        訂單管理
      </Link>
    </>
  )
}
