import './app/global.css'

import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { createBrowserRouter, RouterProvider } from 'react-router'

import { Providers } from './app/Providers'
import { createQueryClient } from './app/queryClient'
import { routes } from './app/routes'

// 正式建置時，整個 mock 都不會包含在內
if (import.meta.env.DEV && import.meta.env.VITE_MOCK) {
  const { startMocking } = await import('./mocks/browser')
  await startMocking(import.meta.env.VITE_MOCK)
}

const root = document.getElementById('root')
if (root === null) throw new Error('找不到 #root')

createRoot(root).render(
  <StrictMode>
    <Providers client={createQueryClient()}>
      <RouterProvider router={createBrowserRouter(routes)} />
    </Providers>
  </StrictMode>,
)
