/** 後端的資料格式，依 docs/API.md「核心資料」。時間皆為 UTC 的 ISO 8601。 */

export type Role = 'admin' | 'user' | 'viewer'

export interface User {
  id: number
  email: string
  role: Role
}

export type SaleStatus = 'not_published' | 'not_started' | 'on_sale' | 'ended'

export interface Zone {
  zone_code: string
  price: number
}

export interface EventContent {
  id: number
  title: string
  description: string
  category: string
  venue: string
  status: 'draft' | 'published'
  sale_status: SaleStatus
  sale_starts_at: string
  sale_ends_at: string
  zones: Zone[]
  version: number
  created_by: number
  created_at: string
}

export interface Event extends EventContent {
  server_time: string
}

export type OrderStatus =
  | 'pending_payment'
  | 'payment_processing'
  | 'paid'
  | 'cancelled'
  | 'expired'

export type PaymentStatus = 'processing' | 'succeeded' | 'failed' | 'refund_pending' | 'refunded'

export interface OrderItem {
  seat_id: number
  zone_code: string
  row_label: string
  seat_number: number
  price: number
}

/** 列表中的訂單。`server_time` 只在列表的最外層。 */
export interface OrderContent {
  id: number
  event: { id: number; title: string; sale_ends_at: string }
  user: { id: number; email: string }
  status: OrderStatus
  items: OrderItem[]
  subtotal: number
  service_fee: number
  total: number
  hold_expires_at: string
  payment: { id: number; status: PaymentStatus } | null
  created_at: string
}

export interface Order extends OrderContent {
  server_time: string
}

/** 沒有倒數的列表不含 `server_time`。 */
export interface CursorPage<T> {
  items: T[]
  next_cursor: string | null
}

export interface Page<T> extends CursorPage<T> {
  server_time: string
}

export type SeatStatus = 'available' | 'held' | 'sold'

export interface SeatLayout {
  event_id: number
  zones: {
    zone_code: string
    rows: { row_label: string; seats: { seat_id: number; seat_number: number }[] }[]
  }[]
}

export interface SeatState {
  seat_id: number
  status: SeatStatus
  version: number
}

export interface SeatSnapshot {
  event_id: number
  seq: number
  seats: SeatState[]
}

/** 一秒內所有 API 副本的合計。該秒沒有任何副本的資料時，除 `at` 外皆為 null。 */
export interface MetricPoint {
  at: string
  rps: number | null
  /** 0～1。沒有請求時為 null。 */
  error_rate: number | null
  latency_ms: { p50: number; p95: number; p99: number } | null
  connections: number | null
  /** 0～1，全站合計。沒有下單時為 null。 */
  purchase_failure_rate: number | null
}

export interface MetricList {
  /** 由舊到新，每秒一筆，固定為整個區間。 */
  items: MetricPoint[]
  server_time: string
  thresholds: { error_rate: number; p95_ms: number; purchase_failure_rate: number }
}

export type AlertRule =
  | 'error_rate'
  | 'latency_p95'
  | 'purchase_failure_rate'
  | 'late_payment_rate'
  | 'background_stalled'

export interface Alert {
  id: number
  rule: AlertRule
  /** 全站為 `system`，活動為 `event:<編號>`，背景工作為工作名稱。 */
  target: string
  /** 觸發當時的活動，之後可能已改名或刪除。 */
  event: { id: number; title: string } | null
  /** 比率為 0～1，延遲為毫秒，背景工作為已等待的秒數。 */
  value: number
  threshold: number
  started_at: string
  last_triggered_at: string
  resolved_at: string | null
}

export interface ManagedUser extends User {
  is_active: boolean
  created_at: string
}

export interface LogEntry {
  /** 寫入日誌的服務的本機時間。 */
  logged_at: string
  service: string
  instance_id: string
  request_id: string | null
  /** 引發此請求的另一個請求，例如金流回呼的付款請求。 */
  parent_request_id: string | null
  level: 'debug' | 'info' | 'warning' | 'error'
  event: string
  /** 欄位依 `event` 而異。 */
  payload: Record<string, unknown>
}

export interface ExportJob {
  id: number
  event_id: number
  timezone: string
  status: 'pending' | 'running' | 'succeeded' | 'failed'
  /** 開始執行前為 null。 */
  total_rows: number | null
  /** 已寫入的訂單數。其他 worker 接手時從頭開始，因此可能變小。 */
  processed_rows: number
  failure_reason: 'internal_error' | null
  created_at: string
  started_at: string | null
  finished_at: string | null
  /** 完成前為 null。 */
  expires_at: string | null
}

export type ImportMode = 'all_or_nothing' | 'skip_invalid'

/** 列表中的匯入 job。 */
export interface ImportJobSummary {
  id: number
  event_id: number
  file_name: string
  mode: ImportMode
  status: 'pending' | 'running' | 'succeeded' | 'failed'
  phase: 'validating' | 'writing' | null
  /** 檢查完整個檔案之前為 null，因 `invalid_file` 或 `too_many_rows` 失敗時也是。 */
  total_rows: number | null
  /** 換階段或由其他 worker 接手時從 0 重新計算，因此可能變小。 */
  processed_rows: number
  imported_count: number
  error_count: number
  failure_reason: 'invalid_file' | 'too_many_rows' | 'invalid_rows' | 'internal_error' | null
  created_at: string
  started_at: string | null
  finished_at: string | null
}

export interface ImportRowError {
  row: number
  reason:
    | 'missing_field'
    | 'invalid_value'
    | 'unknown_zone'
    | 'duplicate_in_file'
    | 'existing_seat'
  message: string
}

export interface ImportJob extends ImportJobSummary {
  /** 依列號排序的前 100 筆。 */
  errors: ImportRowError[]
}
