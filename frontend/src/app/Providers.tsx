import { QueryClientProvider, type QueryClient } from '@tanstack/react-query'
import { App, ConfigProvider } from 'antd'
import zhTW from 'antd/locale/zh_TW'
import type { ReactNode } from 'react'

import { theme } from './theme'

export function Providers({ client, children }: { client: QueryClient; children: ReactNode }) {
  return (
    <ConfigProvider
      theme={theme}
      locale={zhTW}
      // 預設會在兩個中文字的按鈕中間插入空格
      button={{ autoInsertSpace: false }}
    >
      <App>
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      </App>
    </ConfigProvider>
  )
}
