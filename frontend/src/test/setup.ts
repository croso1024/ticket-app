import '@testing-library/jest-dom/vitest'

import { cleanup, configure } from '@testing-library/react'
import { afterAll, afterEach, beforeAll } from 'vitest'

import { server } from './server'

// 與後端的併發測試同時執行，CPU 滿載時預設的 1 秒不足。只影響失敗時的等待時間
configure({ asyncUtilTimeout: 5000 })

// 連線到真正服務的測試使用 node 環境，沒有 window
if (typeof window !== 'undefined') {
  // jsdom 沒有以下功能，Ant Design 會使用
  window.matchMedia ??= (query: string) =>
    ({
      matches: false,
      media: query,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
      addListener: () => undefined,
      removeListener: () => undefined,
    }) as unknown as MediaQueryList

  window.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  }

  // jsdom 不支援虛擬元素的樣式。Ant Design 的表格以此計算捲軸寬度，會印出大量警告
  const { getComputedStyle } = window
  window.getComputedStyle = (element) => getComputedStyle(element)

  // jsdom 沒有 Canvas，因此測試不包含繪製的結果
  HTMLCanvasElement.prototype.getContext = () => null
}

// 沒有對應 mock 的請求視為錯誤，避免測試意外連到真正的服務
beforeAll(() => server.listen({ onUnhandledFrame: 'error' }))
afterEach(() => {
  cleanup()
  server.resetHandlers()
})
afterAll(() => server.close())
