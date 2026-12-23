import { App, Button } from 'antd'
import { NavLink, Outlet } from 'react-router'

import { canBuy, isAdmin, useLogOut, useUser } from '@/features/auth/session'
import { describeError } from '@/shared/errors/messages'

import styles from './Layout.module.css'

export function Layout() {
  const user = useUser()
  const { message } = App.useApp()
  const logOut = useLogOut()

  return (
    <>
      <header className={styles.header}>
        <strong className={styles.brand}>搶票平台</strong>
        <nav className={styles.nav}>
          {isAdmin(user) && <NavLink to="/admin/monitor">監控</NavLink>}
          <NavLink to="/events">活動</NavLink>
          {canBuy(user) && <NavLink to="/orders">我的訂單</NavLink>}
          {isAdmin(user) && (
            <>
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
          onClick={() =>
            logOut.mutate(undefined, {
              onError: (error) => void message.error(`登出失敗：${describeError(error).title}`),
            })
          }
        >
          登出
        </Button>
      </header>
      <Outlet />
    </>
  )
}
