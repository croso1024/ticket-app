import { onTestFinished } from 'vitest'

import { server } from './server'

/** 記錄之後送出的請求，路徑不含 `/api/v1`。 */
export function recordRequests(method: string) {
  const sent: { path: string; body?: unknown }[] = []
  const record = async ({ request }: { request: Request }) => {
    if (request.method !== method) return
    const entry: (typeof sent)[number] = {
      path: new URL(request.url).pathname.replace('/api/v1', ''),
    }
    sent.push(entry)
    const text = await request.clone().text()
    if (text) entry.body = JSON.parse(text)
  }
  server.events.on('request:start', record)
  onTestFinished(() => server.events.removeListener('request:start', record))
  return sent
}
