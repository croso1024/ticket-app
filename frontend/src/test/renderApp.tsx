import { render } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter, RouterProvider } from 'react-router'

import { Providers } from '@/app/Providers'
import { createQueryClient } from '@/app/queryClient'
import { routes } from '@/app/routes'

/** 以真正的路由與元件開啟一個頁面，只有網路是 mock。 */
export function renderApp(path: string) {
  const router = createMemoryRouter(routes, { initialEntries: [path] })
  const queryClient = createQueryClient()
  render(
    <Providers client={queryClient}>
      <RouterProvider router={router} />
    </Providers>,
  )
  return {
    user: userEvent.setup(),
    queryClient,
    router,
    currentPath: () => router.state.location.pathname + router.state.location.search,
  }
}
