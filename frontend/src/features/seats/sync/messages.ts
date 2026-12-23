import type { SeatState } from '@/api/types'

/** 即時連線的訊息，格式見 DESIGN.md「即時座位圖」。 */
export type StreamMessage =
  | { type: 'seats'; from_seq: number; to_seq: number; changes: SeatState[] }
  | {
      type: 'heartbeat'
      seq: number
      delayed: boolean
      /** 伺服器送出的時間，單位為毫秒。沒有提供時為 `null`。 */
      sent_at: number | null
    }
  | { type: 'resync' }

/** 無法辨識的訊息回傳 `null`，日後新增訊息種類時不影響既有的畫面。 */
export function parseMessage(data: unknown): StreamMessage | null {
  if (typeof data !== 'string') return null
  let message: Partial<Record<string, unknown>> | null
  try {
    message = JSON.parse(data) as typeof message
  } catch {
    return null
  }
  switch (message?.type) {
    case 'seats':
      return typeof message.from_seq === 'number' &&
        typeof message.to_seq === 'number' &&
        Array.isArray(message.changes)
        ? (message as unknown as StreamMessage)
        : null
    case 'heartbeat':
      return typeof message.seq === 'number'
        ? {
            type: 'heartbeat',
            seq: message.seq,
            delayed: message.delayed === true,
            sent_at: typeof message.sent_at === 'string' ? Date.parse(message.sent_at) : null,
          }
        : null
    case 'resync':
      return { type: 'resync' }
    default:
      return null
  }
}
