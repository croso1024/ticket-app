import { render } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { ConfigProvider } from 'antd'
import { createMemoryRouter, RouterProvider } from 'react-router'

import { Providers } from '@/app/Providers'
import { createQueryClient } from '@/app/queryClient'
import { routes } from '@/app/routes'

/** 以真正的路由與元件開啟一個頁面，只有網路是 mock。 */
export function renderApp(path: string) {
  const router = createMemoryRouter(routes, { initialEntries: [path] })
  const queryClient = createQueryClient()
  render(
    // jsdom 不會送出動畫結束的事件，視窗與訊息會停在關閉的途中，因此停用動畫
    <ConfigProvider theme={{ token: { motion: false } }}>
      <Providers client={queryClient}>
        <RouterProvider router={router} />
      </Providers>
    </ConfigProvider>,
  )
  return {
    user: userEvent.setup(),
    queryClient,
    router,
    currentPath: () => router.state.location.pathname + router.state.location.search,
  }
}
