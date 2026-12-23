import { hasCode } from '@/api/errors'
import type { SeatSnapshot, SeatState } from '@/api/types'

import { parseMessage, type StreamMessage } from './messages'

export type SyncStatus =
  | 'connecting' // 第一次連線，還沒有任何座位狀態
  | 'live'
  | 'delayed' // 後端回報事件尚未編號，畫面可能延遲（R5）
  | 'resyncing' // 漏了事件，正在重新取得
  | 'reconnecting'
  | 'not_found' // 活動不存在，不再重連

export type SeatStates = ReadonlyMap<number, SeatState>

export interface SeatSyncState {
  status: SyncStatus
  /** 尚未取得任何狀態時為 `null`。 */
  seats: SeatStates | null
}

export interface StreamHandlers {
  onOpen: () => void
  onMessage: (data: unknown) => void
  onClose: (code: number) => void
}

export interface SeatSyncDependencies {
  /** 建立連線，回傳關閉連線的函式。 */
  connect: (handlers: StreamHandlers) => () => void
  fetchSnapshot: (signal: AbortSignal) => Promise<SeatSnapshot>
  /** 登入憑證已失效。 */
  onUnauthenticated: () => void
  /** 斷線後重新取得座位狀態。中斷期間自己的訂單也可能改變（R4）。 */
  onReconnected: () => void
  random?: () => number
}

/** 正常時每 5 秒至少有一則 heartbeat（R6）。 */
export const SILENCE_LIMIT_MS = 15_000
/** 訊息在途中等待超過此時間時重新連線，捨棄積壓的訊息（R9）。 */
export const LAG_LIMIT_MS = 5000
/** 收到 `resync` 時隨機等待的上限，避免所有人同時重新取得。 */
export const RESYNC_MAX_DELAY_MS = 2000
/** 兩次重新取得的最短間隔，避免異常時不斷送出請求。 */
export const MIN_FETCH_INTERVAL_MS = 1000
const BACKOFF_BASE_MS = 1000
const BACKOFF_MAX_MS = 15_000
const STABLE_CONNECTION_MS = 15_000

const CLOSE_UNAUTHENTICATED = 4401
const CLOSE_NOT_FOUND = 4404

type SeatsMessage = Extract<StreamMessage, { type: 'seats' }>

/**
 * 讓座位狀態與後端保持一致，規則見 DESIGN.md「即時座位圖」。
 *
 * 1. 先建立連線並暫存事件，再取得座位狀態，最後套用序號較新的事件。
 * 2. 發現漏了事件（序號不連續，或 heartbeat 的序號較新）時重新取得。
 * 3. 斷線、超過 15 秒沒有訊息，或收到的訊息落後太多時重新連線，從第 1 步開始。
 *
 * 不依賴 React 與瀏覽器的 WebSocket，可單獨測試。
 */
export class SeatSync {
  private state: SeatSyncState = { status: 'connecting', seats: null }
  private readonly listeners = new Set<() => void>()
  private readonly dependencies: SeatSyncDependencies
  private readonly random: () => number

  /** 已套用的最後一個序號。 */
  private seq = 0
  /** 不為 `null` 時正在取得座位狀態，收到的事件暫存於此。 */
  private buffer: SeatsMessage[] | null = null
  private isDelayed = false
  private hasDisconnected = false

  private disconnect: (() => void) | null = null
  private fetching: AbortController | null = null
  private lastFetchAt = Number.NEGATIVE_INFINITY
  private connectionFailures = 0
  private fetchFailures = 0
  /** 這條連線第一次取得座位狀態的時間。 */
  private syncedAt: number | null = null
  /** 這條連線的 heartbeat 由送出到收到，目前最短的時間差。包含兩端時鐘的差異。 */
  private shortestTransit = Number.POSITIVE_INFINITY
  /** 取得期間又收到 `resync`，那份狀態可能早於被丟棄的事件。 */
  private mustRefetch = false
  private silenceTimer: ReturnType<typeof setTimeout> | undefined
  /** 等待重新連線或重新取得，同時只會有一個。 */
  private retryTimer: ReturnType<typeof setTimeout> | undefined

  constructor(dependencies: SeatSyncDependencies) {
    this.dependencies = dependencies
    this.random = dependencies.random ?? Math.random
  }

  readonly subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener)
    return () => this.listeners.delete(listener)
  }

  readonly getState = (): SeatSyncState => this.state

  start(): void {
    this.connect()
  }

  stop(): void {
    this.closeConnection()
  }

  // ---- 連線 ----

  private connect(): void {
    this.closeConnection()
    this.watchForSilence()
    // 關閉後仍可能收到舊連線的事件，因此確認是否為目前的連線
    let isCurrent = true
    const ifCurrent =
      <Args extends unknown[]>(handle: (...args: Args) => void) =>
      (...args: Args) => {
        if (isCurrent) handle(...args)
      }
    const close = this.dependencies.connect({
      onOpen: ifCurrent(() => {
        this.watchForSilence()
        this.resync()
      }),
      onMessage: ifCurrent((data: unknown) => this.receive(data)),
      onClose: ifCurrent((code: number) => this.handleClose(code)),
    })
    this.disconnect = () => {
      isCurrent = false
      close()
    }
  }

  private closeConnection(): void {
    clearTimeout(this.silenceTimer)
    clearTimeout(this.retryTimer)
    this.fetching?.abort()
    this.fetching = null
    this.buffer = null
    this.isDelayed = false
    this.mustRefetch = false
    this.syncedAt = null
    this.shortestTransit = Number.POSITIVE_INFINITY
    this.disconnect?.()
    this.disconnect = null
  }

  private handleClose(code: number): void {
    if (code === CLOSE_NOT_FOUND) {
      this.giveUp()
      return
    }
    // 通知後仍照常重連：使用者可能已在另一個分頁重新登入。確實失效時會離開此頁並呼叫 stop()
    if (code === CLOSE_UNAUTHENTICATED) this.dependencies.onUnauthenticated()
    this.reconnect()
  }

  private reconnect(): void {
    // 連線要維持一段時間才視為恢復。連上後隨即中斷的連線，仍要逐次拉長間隔
    if (this.syncedAt !== null && Date.now() - this.syncedAt >= STABLE_CONNECTION_MS) {
      this.connectionFailures = 0
    }
    this.closeConnection()
    this.hasDisconnected = true
    this.setState({ status: 'reconnecting' })
    this.retryTimer = setTimeout(
      () => this.connect(),
      this.backoff(this.connectionFailures++),
    )
  }

  private giveUp(): void {
    this.closeConnection()
    this.setState({ status: 'not_found' })
  }

  private watchForSilence(): void {
    clearTimeout(this.silenceTimer)
    this.silenceTimer = setTimeout(() => this.reconnect(), SILENCE_LIMIT_MS)
  }

  /** 每次加倍，並加入隨機值，避免服務恢復時所有人同時重連。 */
  private backoff(failures: number): number {
    const limit = Math.min(BACKOFF_BASE_MS * 2 ** failures, BACKOFF_MAX_MS)
    return limit * (0.5 + this.random() / 2)
  }

  // ---- 訊息 ----

  private receive(data: unknown): void {
    this.watchForSilence()
    const message = parseMessage(data)
    switch (message?.type) {
      case 'seats':
        if (this.buffer) this.buffer.push(message)
        else this.apply(message)
        break
      case 'heartbeat':
        if (message.sent_at !== null && this.isLagging(message.sent_at)) {
          this.reconnect()
          return
        }
        this.isDelayed = message.delayed
        // 較小時不處理：剛取得的座位狀態可能比此副本讀到的事件新
        if (this.buffer === null && message.seq > this.seq) this.resync()
        else this.updateStatus()
        break
      case 'resync':
        // 不可放棄進行中的請求，否則連續收到時永遠無法完成。等待中時不需重新計時
        if (this.fetching) this.mustRefetch = true
        else if (this.buffer === null) this.resync(this.random() * RESYNC_MAX_DELAY_MS)
        break
    }
  }

  /**
   * 網路緩慢時，舊訊息會在途中排隊：畫面持續更新，內容卻已過時，其他檢查都無法發現。
   * 兩端的時鐘可能不同，因此不直接計算延遲，只看比最快的一則多花了多少時間。
   */
  private isLagging(sentAt: number): boolean {
    const transit = Date.now() - sentAt
    this.shortestTransit = Math.min(this.shortestTransit, transit)
    return transit - this.shortestTransit > LAG_LIMIT_MS
  }

  private apply(message: SeatsMessage): void {
    if (message.to_seq <= this.seq) return
    if (message.from_seq > this.seq + 1) {
      this.resync()
      this.buffer?.push(message)
      return
    }
    this.seq = message.to_seq
    this.merge(message.changes)
  }

  // ---- 取得座位狀態 ----

  private resync(delay = 0): void {
    this.buffer ??= []
    this.updateStatus()
    const untilAllowed = this.lastFetchAt + MIN_FETCH_INTERVAL_MS - Date.now()
    const wait = Math.max(delay, untilAllowed)
    clearTimeout(this.retryTimer)
    if (wait <= 0) this.fetchSnapshot()
    else this.retryTimer = setTimeout(() => this.fetchSnapshot(), wait)
  }

  private fetchSnapshot(): void {
    this.lastFetchAt = Date.now()
    const controller = new AbortController()
    this.fetching = controller
    this.dependencies.fetchSnapshot(controller.signal).then(
      (snapshot) => {
        if (!controller.signal.aborted) this.load(snapshot)
      },
      (error: unknown) => {
        if (!controller.signal.aborted) this.handleFetchError(error)
      },
    )
  }

  private load(snapshot: SeatSnapshot): void {
    const buffered = this.buffer ?? []
    this.fetching = null
    this.buffer = null
    this.fetchFailures = 0
    this.syncedAt ??= Date.now()
    this.seq = snapshot.seq
    this.merge(snapshot.seats)
    if (this.hasDisconnected) {
      this.hasDisconnected = false
      this.dependencies.onReconnected()
    }
    for (const message of buffered) {
      // 套用途中又發現漏了事件時，其餘的事件繼續暫存
      if (this.buffer) (this.buffer as SeatsMessage[]).push(message)
      else this.apply(message)
    }
    if (this.mustRefetch) {
      this.mustRefetch = false
      if (this.buffer === null) this.resync(this.random() * RESYNC_MAX_DELAY_MS)
    }
  }

  private handleFetchError(error: unknown): void {
    this.fetching = null
    if (hasCode(error, 'not_found')) {
      this.giveUp()
      return
    }
    if (hasCode(error, 'unauthenticated')) this.dependencies.onUnauthenticated()
    this.resync(this.backoff(this.fetchFailures++))
  }

  // ---- 狀態 ----

  /** 座位的 `version` 較舊時忽略。 */
  private merge(changes: readonly SeatState[]): void {
    const seats = new Map(this.state.seats)
    for (const change of changes) {
      const current = seats.get(change.seat_id)
      if (current === undefined || change.version > current.version) {
        seats.set(change.seat_id, change)
      }
    }
    this.setState({ seats, status: this.connectedStatus() })
  }

  private updateStatus(): void {
    this.setState({ status: this.connectedStatus() })
  }

  private connectedStatus(): SyncStatus {
    if (this.buffer) {
      if (this.hasDisconnected) return 'reconnecting'
      return this.state.seats ? 'resyncing' : 'connecting'
    }
    return this.isDelayed ? 'delayed' : 'live'
  }

  private setState(change: Partial<SeatSyncState>): void {
    const next = { ...this.state, ...change }
    if (next.status === this.state.status && next.seats === this.state.seats) return
    this.state = next
    this.listeners.forEach((notify) => notify())
  }
}
