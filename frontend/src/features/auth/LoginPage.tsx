import { Link, Navigate, useLocation, useSearchParams } from 'react-router'

import { NoticeBox } from '@/shared/errors/NoticeBox'
import { safeReturnTo } from '@/shared/navigation'

import { AuthForm } from './AuthForm'
import { useLogIn, useSession } from './session'

/** 註冊完成後帶到登入頁的資料。 */
export interface LoginState {
  registeredEmail?: string
}

export function LoginPage() {
  const [searchParams] = useSearchParams()
  const registeredEmail = (useLocation().state as LoginState | null)?.registeredEmail
  const session = useSession()
  const logIn = useLogIn()

  // 登入成功後也由此離開
  if (session.data) return <Navigate to={safeReturnTo(searchParams.get('returnTo'))} replace />

  return (
    <AuthForm
      title="登入"
      submitText="登入"
      passwordAutoComplete="current-password"
      initialEmail={registeredEmail}
      notice={
        registeredEmail && (
          <NoticeBox notice={{ tone: 'info', title: '註冊完成', body: '請以新帳號登入。' }} />
        )
      }
      error={logIn.error}
      isSubmitting={logIn.isPending}
      onSubmit={(credentials) => logIn.mutate(credentials)}
      footer={
        <>
          還沒有帳號？<Link to={{ pathname: '/register', search: searchParams.toString() }}>註冊</Link>
        </>
      }
    />
  )
}
