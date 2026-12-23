import type { OrderRequest } from '@/api/orders'
import type {
  EventContent,
  Order,
  OrderContent,
  OrderStatus,
  PaymentStatus,
  SaleStatus,
  SeatLayout,
  SeatSnapshot,
  SeatState,
  SeatStatus,
  User,
} from '@/api/types'
import { MAX_SEATS, serviceFee } from '@/shared/format'

export interface MockSeat {
  seat_id: number
  zone_code: string
  row_label: string
  seat_number: number
  status: SeatStatus
  version: number
  orderId: number | null
}

export interface MockZone {
  zone_code: string
  price: number
  /** 每排的名稱與座位號碼。 */
  rows: { row_label: string; seat_numbers: number[] }[]
}

type EventFields = Omit<EventContent, 'zones' | 'sale_status'>

interface MockEvent extends EventFields {
  zones: MockZone[]
  seats: MockSeat[]
  seq: number
}

/** 業務上的拒絕，由 handlers 轉為錯誤回應。 */
export class Rejection extends Error {
  readonly status: number
  readonly code: string
  readonly details: Record<string, unknown>

  constructor(status: number, code: string, details: Record<string, unknown> = {}) {
    super(code)
    this.status = status
    this.code = code
    this.details = details
  }
}

export interface SeatChange {
  eventId: number
  seq: number
  changes: SeatState[]
}

const iso = (time: number) => new Date(time).toISOString()

/**
 * 模擬後端的活動、座位與訂單，規則依 DESIGN.md。只在瀏覽器或測試的記憶體內，重新整理後即重置。
 *
 * 不模擬資料庫的並行行為；是否超賣、限購是否正確由後端的測試保證。
 */
export class TicketingMock {
  holdSeconds = 300
  paymentDelayMs = 1500
  refundDelayMs = 3000
  /** 下一次付款的結果。 */
  paymentResult: 'succeeded' | 'failed' = 'succeeded'

  private readonly events = new Map<number, MockEvent>()
  private readonly orders: OrderContent[] = []
  private readonly saved = new Map<string, { content: string; run: () => Order }>()
  private readonly listeners = new Set<(change: SeatChange) => void>()
  private nextSeatId = 1
  private nextOrderId = 3001
  private nextPaymentId = 9001

  addEvent(fields: Partial<EventFields> & { id: number }, zones: MockZone[]): void {
    const now = Date.now()
    const seats = zones.flatMap((zone) =>
      zone.rows.flatMap(({ row_label, seat_numbers }) =>
        seat_numbers.map<MockSeat>((seat_number) => ({
          seat_id: this.nextSeatId++,
          zone_code: zone.zone_code,
          row_label,
          seat_number,
          status: 'available',
          version: 1,
          orderId: null,
        })),
      ),
    )
    this.events.set(fields.id, {
      title: '冬日星光演唱會',
      description: '',
      category: '演唱會',
      venue: '範例體育館',
      status: 'published',
      sale_starts_at: iso(now - 3_600_000),
      sale_ends_at: iso(now + 7 * 86_400_000),
      version: 2,
      created_by: 1,
      created_at: iso(now - 86_400_000),
      ...fields,
      zones,
      seats,
      seq: 0,
    })
  }

  onSeatChange(listener: (change: SeatChange) => void): () => void {
    this.listeners.add(listener)
    return () => this.listeners.delete(listener)
  }

  // ---- 活動 ----

  listEvents(user: User): EventContent[] {
    return [...this.events.values()]
      .filter((event) => canSee(user, event))
      .map((event) => this.eventContent(event))
  }

  getEvent(user: User, id: number): EventContent {
    return this.eventContent(this.visibleEvent(user, id))
  }

  endSale(id: number): EventContent {
    const event = this.events.get(id)
    if (!event) throw new Rejection(404, 'not_found')
    const status = saleStatus(event)
    if (status === 'not_published') {
      throw new Rejection(409, 'sale_not_open', { reason: status })
    }
    if (status !== 'ended') {
      event.sale_ends_at = iso(Date.now())
      event.version += 1
      for (const order of this.orders) {
        if (order.event.id === id) order.event.sale_ends_at = event.sale_ends_at
      }
    }
    return this.eventContent(event)
  }

  // ---- 座位 ----

  getLayout(user: User, eventId: number): SeatLayout {
    const { seats, zones } = this.visibleEvent(user, eventId)
    const ids = new Map(seats.map((seat) => [seatKey(seat), seat.seat_id]))
    return {
      event_id: eventId,
      zones: zones.map(({ zone_code, rows }) => ({
        zone_code,
        rows: rows.map(({ row_label, seat_numbers }) => ({
          row_label,
          seats: seat_numbers.map((seat_number) => ({
            seat_id: ids.get(seatKey({ zone_code, row_label, seat_number })) ?? 0,
            seat_number,
          })),
        })),
      })),
    }
  }

  getSnapshot(user: User, eventId: number): SeatSnapshot {
    const { seq, seats } = this.visibleEvent(user, eventId)
    return { event_id: eventId, seq, seats: seats.map(seatState) }
  }

  currentSeq(eventId: number): number {
    return this.events.get(eventId)?.seq ?? 0
  }

  /** 其他使用者造成的變化。 */
  changeSeats(eventId: number, change: (seats: MockSeat[]) => [MockSeat, SeatStatus][]): void {
    const event = this.events.get(eventId)
    if (event) this.applySeats(event, change(event.seats), null)
  }

  // ---- 訂單 ----

  createOrder(user: User, body: OrderRequest, key: string | null): { order: Order; replayed: boolean } {
    if (key === null) throw new Rejection(400, 'idempotency_key_required')
    const savedKey = `${user.id}:${key}`
    const content = JSON.stringify(body)
    const previous = this.saved.get(savedKey)
    if (previous) {
      if (previous.content !== content) throw new Rejection(422, 'idempotency_key_reused')
      return { order: previous.run(), replayed: true }
    }
    try {
      const order = this.placeOrder(user, body)
      const saved = structuredClone(order)
      this.saved.set(savedKey, { content, run: () => withServerTime(saved) })
      return { order, replayed: false }
    } catch (error) {
      const isBusinessFailure =
        error instanceof Rejection &&
        ['sale_not_open', 'purchase_limit_exceeded', 'seats_unavailable'].includes(error.code)
      if (isBusinessFailure) {
        this.saved.set(savedKey, {
          content,
          run: () => {
            throw error
          },
        })
      }
      throw error
    }
  }

  listOrders(user: User, eventId: number | null, statuses: string[]): OrderContent[] {
    return this.listAllOrders(user.id, eventId, statuses)
  }

  /** `userId` 為 `null` 時不限使用者。角色由 handlers 檢查。 */
  listAllOrders(userId: number | null, eventId: number | null, statuses: string[]): OrderContent[] {
    this.releaseExpired()
    return this.orders
      .filter(
        (order) =>
          (userId === null || order.user.id === userId) &&
          (eventId === null || order.event.id === eventId) &&
          (statuses.length === 0 || statuses.includes(order.status)),
      )
      .toReversed()
  }

  getOrder(user: User, id: number): Order {
    return withServerTime(this.visibleOrder(user, id))
  }

  startPayment(user: User, id: number): Order {
    const order = this.visibleOrder(user, id)
    if (order.user.id !== user.id) throw new Rejection(403, 'forbidden')
    if (order.status === 'expired') throw new Rejection(409, 'order_expired')
    if (order.status === 'payment_processing') throw new Rejection(409, 'payment_in_progress')
    if (order.status !== 'pending_payment') {
      throw new Rejection(409, 'order_state_conflict', { status: order.status })
    }
    this.update(order, 'payment_processing', 'processing', this.nextPaymentId++)
    const result = this.paymentResult
    setTimeout(() => this.finishPayment(order, result), this.paymentDelayMs)
    return withServerTime(order)
  }

  cancelOrder(user: User, id: number): Order {
    const order = this.visibleOrder(user, id)
    if (order.status === 'cancelled') return withServerTime(order)
    if (order.status === 'expired') throw new Rejection(409, 'order_expired')
    if (order.status === 'payment_processing') throw new Rejection(409, 'payment_in_progress')
    if (order.status === 'paid') {
      const isEnded = Date.now() >= Date.parse(order.event.sale_ends_at)
      if (isEnded && user.role !== 'admin') throw new Rejection(409, 'cancellation_not_allowed')
      this.update(order, 'cancelled', 'refund_pending')
      this.scheduleRefund(order)
    } else {
      this.update(order, 'cancelled')
    }
    this.releaseSeats(order)
    return withServerTime(order)
  }

  /** 後端由背景工作執行；此處於每次讀取前執行，瀏覽器中另外每秒執行一次。 */
  releaseExpired(): void {
    for (const order of this.orders) {
      const isHolding = order.status === 'pending_payment' || order.status === 'payment_processing'
      if (isHolding && Date.now() >= Date.parse(order.hold_expires_at)) {
        this.update(order, 'expired')
        this.releaseSeats(order)
      }
    }
  }

  private placeOrder(user: User, body: OrderRequest): Order {
    this.releaseExpired()
    const event = this.visibleEvent(user, body.event_id)
    const status = saleStatus(event)
    if (status !== 'on_sale') throw new Rejection(409, 'sale_not_open', { reason: status })

    const quantity = 'seat_ids' in body ? body.seat_ids.length : body.quantity
    const used = this.listOrders(user, event.id, ['pending_payment', 'payment_processing', 'paid'])
      .flatMap((order) => order.items).length
    if (used + quantity > MAX_SEATS) {
      throw new Rejection(409, 'purchase_limit_exceeded', {
        limit: MAX_SEATS,
        remaining: MAX_SEATS - used,
      })
    }

    let seats: MockSeat[]
    if ('seat_ids' in body) {
      seats = event.seats.filter((seat) => body.seat_ids.includes(seat.seat_id))
      const taken = seats.filter((seat) => seat.status !== 'available')
      if (taken.length > 0) {
        throw new Rejection(409, 'seats_unavailable', { seat_ids: taken.map((seat) => seat.seat_id) })
      }
    } else {
      seats = event.seats
        .filter((seat) => seat.zone_code === body.zone_code && seat.status === 'available')
        .slice(0, quantity)
      if (seats.length < quantity) throw new Rejection(409, 'seats_unavailable')
    }

    const items = seats.map(({ seat_id, zone_code, row_label, seat_number }) => ({
      seat_id,
      zone_code,
      row_label,
      seat_number,
      price: event.zones.find((zone) => zone.zone_code === zone_code)?.price ?? 0,
    }))
    const subtotal = items.reduce((total, item) => total + item.price, 0)
    const now = Date.now()
    const order: OrderContent = {
      id: this.nextOrderId++,
      event: { id: event.id, title: event.title, sale_ends_at: event.sale_ends_at },
      user: { id: user.id, email: user.email },
      status: 'pending_payment',
      items,
      subtotal,
      service_fee: serviceFee(subtotal),
      total: subtotal + serviceFee(subtotal),
      hold_expires_at: iso(now + this.holdSeconds * 1000),
      payment: null,
      created_at: iso(now),
    }
    this.orders.push(order)
    this.applySeats(event, seats.map((seat) => [seat, 'held']), order.id)
    return withServerTime(order)
  }

  private finishPayment(order: OrderContent, result: 'succeeded' | 'failed'): void {
    this.releaseExpired()
    if (order.status !== 'payment_processing') {
      // 訂單已逾時，付款成功時一律退款（B2）
      this.update(order, order.status, result === 'succeeded' ? 'refund_pending' : 'failed')
      if (result === 'succeeded') this.scheduleRefund(order)
    } else if (result === 'failed') {
      this.update(order, 'pending_payment', 'failed')
    } else {
      this.update(order, 'paid', 'succeeded')
      const event = this.events.get(order.event.id)
      if (event) this.applySeats(event, this.seatsOf(event, order).map((seat) => [seat, 'sold']), order.id)
    }
  }

  private scheduleRefund(order: OrderContent): void {
    setTimeout(() => this.update(order, order.status, 'refunded'), this.refundDelayMs)
  }

  private update(
    order: OrderContent,
    status: OrderStatus,
    payment?: PaymentStatus,
    paymentId = order.payment?.id ?? 0,
  ): void {
    order.status = status
    if (payment) order.payment = { id: paymentId, status: payment }
  }

  private releaseSeats(order: OrderContent): void {
    const event = this.events.get(order.event.id)
    if (event) {
      this.applySeats(event, this.seatsOf(event, order).map((seat) => [seat, 'available']), null)
    }
  }

  private seatsOf(event: MockEvent, order: OrderContent): MockSeat[] {
    return event.seats.filter((seat) => seat.orderId === order.id)
  }

  private applySeats(event: MockEvent, changes: [MockSeat, SeatStatus][], orderId: number | null): void {
    if (changes.length === 0) return
    for (const [seat, status] of changes) {
      seat.status = status
      seat.version += 1
      seat.orderId = orderId
    }
    event.seq += 1
    const change = { eventId: event.id, seq: event.seq, changes: changes.map(([seat]) => seatState(seat)) }
    this.listeners.forEach((notify) => notify(change))
  }

  private visibleEvent(user: User, id: number): MockEvent {
    const event = this.events.get(id)
    if (!event || !canSee(user, event)) throw new Rejection(404, 'not_found')
    return event
  }

  private visibleOrder(user: User, id: number): OrderContent {
    this.releaseExpired()
    const order = this.orders.find((item) => item.id === id)
    if (!order || (order.user.id !== user.id && user.role !== 'admin')) {
      throw new Rejection(404, 'not_found')
    }
    return order
  }

  private eventContent(event: MockEvent): EventContent {
    const { zones, seats, seq, ...fields } = event
    return {
      ...fields,
      sale_status: saleStatus(fields),
      zones: zones.map(({ zone_code, price }) => ({ zone_code, price })),
    }
  }
}

function canSee(user: User, event: EventFields): boolean {
  return event.status === 'published' || user.role === 'admin' || event.created_by === user.id
}

function saleStatus(event: Pick<EventFields, 'status' | 'sale_starts_at' | 'sale_ends_at'>): SaleStatus {
  if (event.status !== 'published') return 'not_published'
  if (Date.now() >= Date.parse(event.sale_ends_at)) return 'ended'
  return Date.now() < Date.parse(event.sale_starts_at) ? 'not_started' : 'on_sale'
}

const seatState = ({ seat_id, status, version }: MockSeat): SeatState => ({ seat_id, status, version })

const seatKey = (seat: Pick<MockSeat, 'zone_code' | 'row_label' | 'seat_number'>) =>
  JSON.stringify([seat.zone_code, seat.row_label, seat.seat_number])

const withServerTime = (order: OrderContent): Order => ({
  ...structuredClone(order),
  server_time: iso(Date.now()),
})

/** 每排座位數相同的區域。 */
export function regularZone(zone_code: string, price: number, rows: number, seatsPerRow: number): MockZone {
  const seat_numbers = Array.from({ length: seatsPerRow }, (_, index) => index + 1)
  return {
    zone_code,
    price,
    rows: Array.from({ length: rows }, (_, index) => ({ row_label: String(index + 1), seat_numbers })),
  }
}
