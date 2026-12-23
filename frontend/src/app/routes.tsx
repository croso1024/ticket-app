import { lazy, Suspense } from 'react'
import { Navigate, type RouteObject } from 'react-router'

import { ApiError } from '@/api/errors'
import { LoginPage } from '@/features/auth/LoginPage'
import { RegisterPage } from '@/features/auth/RegisterPage'
import { AdminOrdersPage } from '@/features/admin/AdminOrdersPage'
import { LogsPage } from '@/features/admin/LogsPage'
import { UsersPage } from '@/features/admin/UsersPage'
import { RequireAdmin } from '@/features/auth/RequireAdmin'
import { RequireBuyer } from '@/features/auth/RequireBuyer'
import { RequireLogin } from '@/features/auth/RequireLogin'
import { RequireOrganizer } from '@/features/auth/RequireOrganizer'
import { EventManagePage } from '@/features/events/EventManagePage'
import { EventNewPage } from '@/features/events/EventNewPage'
import { EventPage } from '@/features/events/EventPage'
import { EventsPage } from '@/features/events/EventsPage'
import { OrderPage } from '@/features/orders/OrderPage'
import { OrdersPage } from '@/features/orders/OrdersPage'
import { ReportsPage } from '@/features/reports/ReportsPage'
import { PageError, PageLoading } from '@/shared/PageState'

import { Layout } from './Layout'

// 圖表套件很大，只有 Admin 需要，因此另外下載
const MonitorPage = lazy(() => import('@/features/monitoring/MonitorPage'))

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
              { path: '/events', element: <EventsPage /> },
              { path: '/events/:eventId', element: <EventPage /> },
              { path: '/events/:eventId/reports', element: <ReportsPage /> },
              {
                element: <RequireOrganizer />,
                children: [
                  { path: '/events/new', element: <EventNewPage /> },
                  { path: '/events/:eventId/manage', element: <EventManagePage /> },
                ],
              },
              {
                element: <RequireBuyer />,
                children: [
                  { path: '/orders', element: <OrdersPage /> },
                  { path: '/orders/:orderId', element: <OrderPage /> },
                ],
              },
              {
                element: <RequireAdmin />,
                children: [
                  {
                    path: '/admin/monitor',
                    element: (
                      <Suspense fallback={<PageLoading />}>
                        <MonitorPage />
                      </Suspense>
                    ),
                  },
                  { path: '/admin/orders', element: <AdminOrdersPage /> },
                  { path: '/admin/users', element: <UsersPage /> },
                  { path: '/admin/logs', element: <LogsPage /> },
                ],
              },
              { path: '*', element: <PageError error={new ApiError('not_found')} /> },
            ],
          },
        ],
      },
    ],
  },
]
