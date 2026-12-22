import { Button, Form, Input } from 'antd'
import { useEffect, type ReactNode } from 'react'

import type { Credentials } from '@/api/auth'
import { fieldErrors } from '@/api/errors'
import { ErrorNotice } from '@/shared/errors/NoticeBox'

import styles from './AuthForm.module.css'

interface AuthFormProps {
  title: string
  submitText: string
  passwordAutoComplete: 'current-password' | 'new-password'
  passwordHint?: string
  initialEmail?: string
  notice?: ReactNode
  error: Error | null
  errorAction?: ReactNode
  isSubmitting: boolean
  onSubmit: (credentials: Credentials) => void
  footer: ReactNode
}

/** 登入與註冊共用。格式由後端檢查，前端只確認有填寫。 */
export function AuthForm(props: AuthFormProps) {
  const [form] = Form.useForm<Credentials>()
  const { error } = props

  useEffect(() => {
    form.setFields(
      fieldErrors(error)
        .filter(({ field }) => field === 'email' || field === 'password')
        .map(({ field, message }) => ({ name: field as keyof Credentials, errors: [message] })),
    )
  }, [form, error])

  return (
    <main className={styles.page}>
      <div className={styles.card}>
        <span className={styles.brand}>搶票平台</span>
        <h1>{props.title}</h1>
        {error ? <ErrorNotice error={error}>{props.errorAction}</ErrorNotice> : props.notice}
        <Form
          form={form}
          layout="vertical"
          requiredMark={false}
          initialValues={{ email: props.initialEmail ?? '' }}
          onFinish={props.onSubmit}
        >
          <Form.Item
            name="email"
            label="Email"
            rules={[{ required: true, whitespace: true, message: '請輸入 email' }]}
          >
            <Input autoComplete="username" inputMode="email" size="large" />
          </Form.Item>
          <Form.Item
            name="password"
            label="密碼"
            extra={props.passwordHint}
            rules={[{ required: true, message: '請輸入密碼' }]}
          >
            <Input.Password autoComplete={props.passwordAutoComplete} size="large" />
          </Form.Item>
          <Button type="primary" htmlType="submit" size="large" block loading={props.isSubmitting}>
            {props.submitText}
          </Button>
        </Form>
        <div>{props.footer}</div>
      </div>
    </main>
  )
}
