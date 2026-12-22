import { useMutation } from '@tanstack/react-query'
import { Link, useNavigate, useSearchParams } from 'react-router'

import { register } from '@/api/auth'
import { hasCode } from '@/api/errors'

import { AuthForm } from './AuthForm'
import type { LoginState } from './LoginPage'

export function RegisterPage() {
  const [searchParams] = useSearchParams()
  const navigate = useNavigate()
  const loginLink = { pathname: '/login', search: searchParams.toString() }
  const registration = useMutation({
    mutationFn: register,
    // 註冊不會自動登入
    onSuccess: (user) => {
      const state: LoginState = { registeredEmail: user.email }
      return navigate(loginLink, { state })
    },
  })

  return (
    <AuthForm
      title="註冊"
      submitText="註冊"
      passwordAutoComplete="new-password"
      passwordHint="8～128 個字元"
      error={registration.error}
      errorAction={
        hasCode(registration.error, 'email_already_registered') && (
          <Link to={loginLink}>前往登入</Link>
        )
      }
      isSubmitting={registration.isPending}
      onSubmit={(credentials) => registration.mutate(credentials)}
      footer={
        <>
          已經有帳號？<Link to={loginLink}>登入</Link>
        </>
      }
    />
  )
}
