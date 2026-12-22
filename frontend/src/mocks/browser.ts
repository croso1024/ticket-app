import type { RequestHandler } from 'msw'
import { setupWorker } from 'msw/browser'

/** 各領域的 mock。後端完成後，由 VITE_MOCK 移除對應的名稱即可改用真正的 API。 */
const DOMAINS: Record<string, () => RequestHandler[]> = {}

export async function startMocking(setting: string): Promise<void> {
  const handlers = setting.split(',').flatMap((name) => {
    const create = DOMAINS[name.trim()]
    if (create === undefined) {
      throw new Error(`VITE_MOCK 沒有「${name}」，可使用：${Object.keys(DOMAINS).join('、')}`)
    }
    return create()
  })
  await setupWorker(...handlers).start({ onUnhandledFrame: 'bypass' })
}
