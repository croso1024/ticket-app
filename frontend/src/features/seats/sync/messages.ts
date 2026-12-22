import type { SeatState } from '@/api/types'

/** 即時連線的訊息，格式見 DESIGN.md「即時座位圖」。 */
export type StreamMessage =
  | { type: 'seats'; from_seq: number; to_seq: number; changes: SeatState[] }
  | { type: 'heartbeat'; seq: number; delayed: boolean }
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
        ? { type: 'heartbeat', seq: message.seq, delayed: message.delayed === true }
        : null
    case 'resync':
      return { type: 'resync' }
    default:
      return null
  }
}
