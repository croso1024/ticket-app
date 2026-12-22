import { Navigate, type RouteObject } from 'react-router'

import { ApiError } from '@/api/errors'
import { LoginPage } from '@/features/auth/LoginPage'
import { RegisterPage } from '@/features/auth/RegisterPage'
import { RequireLogin } from '@/features/auth/RequireLogin'
import { PageError } from '@/shared/PageState'

import { Layout } from './Layout'

/**
 * 第一層路徑必須與 infra/gateway/nginx.conf 一致，否則重新整理頁面會得到 404。
 * 由 routes.test.ts 檢查。
 */
export const routes: RouteObject[] = [
  {
    errorElement: <PageError error={null} />,
    children: [
      { path: '/login', element: <LoginPage /> },
      { path: '/register', element: <RegisterPage /> },
      {
        element: <RequireLogin />,
        children: [
          {
            element: <Layout />,
            children: [
              { path: '/', element: <Navigate to="/events" replace /> },
              { path: '/events', element: null },
              { path: '/orders', element: null },
              { path: '*', element: <PageError error={new ApiError('not_found')} /> },
            ],
          },
        ],
      },
    ],
  },
]
