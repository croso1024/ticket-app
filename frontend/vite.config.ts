import { fileURLToPath } from 'node:url'

import react from '@vitejs/plugin-react'
import { msw } from 'msw/vite'
import { defineConfig } from 'vitest/config'

// 開發時轉送 API 的目的地。後端沒有 CORS 標頭，瀏覽器必須視為相同來源
const API_TARGET = process.env.API_TARGET ?? 'http://127.0.0.1:8081'

export default defineConfig(({ command }) => ({
  plugins: [
    react(),
    // 提供 mock 的 worker script。此套件在建置時也會輸出該檔案，因此只在開發伺服器啟用
    command === 'serve' && msw({ mode: 'worker-only' }),
  ],
  resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
  server: {
    // cookie 不區分 port。使用 127.0.0.1，才不會與開在 localhost 的其他服務互相覆蓋登入憑證
    host: '127.0.0.1',
    port: 5173,
    strictPort: true,
    proxy: { '/api': { target: API_TARGET, ws: true } },
  },
  test: {
    environment: 'jsdom',
    environmentOptions: { jsdom: { url: 'http://127.0.0.1:5173/' } },
    setupFiles: ['./src/test/setup.ts'],
    // 找不到元素時不印出整個 DOM，否則看不到真正的錯誤
    env: { DEBUG_PRINT_LIMIT: '0' },
    // 一行測試指令會同時執行後端的併發測試，CPU 滿載時可能慢數倍
    testTimeout: 30_000,
    restoreMocks: true,
  },
}))
