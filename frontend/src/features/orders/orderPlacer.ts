import type { OrderRequest } from '@/api/orders'
import { hasCode, isSystemError } from '@/api/errors'
import type { Order, OrderContent } from '@/api/types'

/** 前一次沒有收到結果的請求，後來發現已經成功。 */
export class PreviousOrderFound extends Error {
  readonly orderId: number

  constructor(orderId: number) {
    super('前一次的請求已建立訂單')
    this.orderId = orderId
  }
}

export interface OrderPlacerDependencies {
  send: (body: OrderRequest, idempotencyKey: string) => Promise<Order>
  /** 重新取得自己在此活動的訂單。 */
  fetchOrders: () => Promise<OrderContent[]>
  wait: (milliseconds: number) => Promise<void>
  createKey: () => string
}

interface Attempt {
  key: string
  body: OrderRequest
  /** 曾經沒有收到明確的結果，因此訂單可能已經建立。 */
  isUncertain: boolean
  /** 送出前已知的訂單，用於判斷之後出現的訂單是否由這次請求建立。無法得知時為 `null`。 */
  knownOrderIds: readonly number[] | null
}

const CONFIRM_INTERVAL_MS = 1000
const MAX_CONFIRMATIONS = 10
/** 系統錯誤時自動重送的間隔。之後由使用者決定是否再試，避免系統異常時所有人不斷重送。 */
const RETRY_DELAYS_MS = [1000, 3000]

/**
 * 送出訂單，並決定何時沿用 idempotency key（B27）。
 *
 * - 每次按下「鎖定」都使用新的 key。
 * - 只有結果不明時沿用：請求逾時、`idempotency_in_progress` 或系統錯誤。
 * - 結果不明時改選座位，須先確認前一次是否已經成功。
 */
export class OrderPlacer {
  private unresolved: Attempt | null = null
  private readonly dependencies: OrderPlacerDependencies

  constructor(dependencies: OrderPlacerDependencies) {
    this.dependencies = dependencies
  }

  /** `onUncertain` 於第一次沒有得到明確結果、開始自動確認時呼叫。 */
  async place(
    body: OrderRequest,
    knownOrderIds: readonly number[] | null,
    onUncertain: () => void = () => undefined,
  ): Promise<Order> {
    if (this.unresolved !== null && contentOf(this.unresolved.body) !== contentOf(body)) {
      await this.resolvePrevious(this.unresolved)
    }
    const attempt = (this.unresolved ??= {
      key: this.dependencies.createKey(),
      body,
      isUncertain: false,
      knownOrderIds,
    })
    try {
      const order = await this.sendUntilResolved(attempt, () => {
        attempt.isUncertain = true
        onUncertain()
      })
      this.unresolved = null
      return order
    } catch (error) {
      // 這兩種錯誤在檢查 key 之前就被拒絕，不能說明前一次的結果
      const isRejectedEarly = hasCode(error, 'unauthenticated', 'forbidden')
      if (!isUncertain(error) && !(isRejectedEarly && attempt.isUncertain)) this.unresolved = null
      throw error
    }
  }

  private async resolvePrevious(previous: Attempt): Promise<void> {
    const orders = await this.dependencies.fetchOrders()
    this.unresolved = null
    const known = previous.knownOrderIds
    // 不知道送出前有哪些訂單時改為比對內容，寧可請使用者確認，也不重複鎖定
    const created = orders.find((order) =>
      known ? !known.includes(order.id) : isSameSelection(order, previous.body),
    )
    if (created) throw new PreviousOrderFound(created.id)
  }

  private async sendUntilResolved(
    { body, key }: Attempt,
    onUncertain: () => void,
  ): Promise<Order> {
    let confirmations = 0
    let retries = 0
    for (;;) {
      try {
        return await this.dependencies.send(body, key)
      } catch (error) {
        let delay: number | undefined
        if (hasCode(error, 'idempotency_in_progress')) {
          if (confirmations++ < MAX_CONFIRMATIONS) delay = CONFIRM_INTERVAL_MS
        } else if (isSystemError(error)) {
          delay = RETRY_DELAYS_MS[retries++]
        }
        if (delay === undefined) throw error
        onUncertain()
        await this.dependencies.wait(delay)
      }
    }
  }
}

/** 無法得知訂單是否已經建立。 */
export function isUncertain(error: unknown): boolean {
  return hasCode(error, 'idempotency_in_progress') || isSystemError(error)
}

function isSameSelection({ items }: OrderContent, body: OrderRequest): boolean {
  return 'seat_ids' in body
    ? items.length === body.seat_ids.length &&
        items.every((item) => body.seat_ids.includes(item.seat_id))
    : items.length === body.quantity && items.every((item) => item.zone_code === body.zone_code)
}

/** 座位的順序不同時仍視為相同內容，與後端的規則一致（B18）。 */
function contentOf(body: OrderRequest): string {
  return 'seat_ids' in body
    ? JSON.stringify([body.event_id, [...body.seat_ids].sort((a, b) => a - b)])
    : JSON.stringify([body.event_id, body.zone_code, body.quantity])
}

/** 不使用 `crypto.randomUUID()`：以區域網路的 http 網址開啟時，瀏覽器不提供。 */
export function createIdempotencyKey(): string {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) =>
    byte.toString(16).padStart(2, '0'),
  ).join('')
}
