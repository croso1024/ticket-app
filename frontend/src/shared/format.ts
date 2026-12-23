export const formatNumber = (value: number) => value.toLocaleString('en-US')
export const formatMoney = (value: number) => `NT$${formatNumber(value)}`

const pad = (value: number) => String(value).padStart(2, '0')

/** 使用者所在時區的時間，例如 `12/24 12:00`。不是今年時加上年份。 */
export function formatDateTime(time: string): string {
  const date = new Date(time)
  const year = date.getFullYear() === new Date().getFullYear() ? '' : `${date.getFullYear()}/`
  return `${year}${pad(date.getMonth() + 1)}/${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}

/** 0～1 的比率，例如 `0.22%`、`17.9%`。 */
export function formatPercent(rate: number): string {
  const percent = rate * 100
  return `${Number(percent.toFixed(percent < 10 ? 2 : 1))}%`
}

/** 使用者所在時區的時刻，例如 `12:00:05`。 */
export function formatClock(time: string): string {
  const date = new Date(time)
  return `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
}

/** 例如 `12/24 12:00:05 至 12:01:20`。跨日時兩者都有日期。 */
export function formatPeriod(start: string, end: string): string {
  const isSameDay = new Date(start).toDateString() === new Date(end).toDateString()
  return `${formatDateTimeSeconds(start)} 至 ${isSameDay ? formatClock(end) : formatDateTimeSeconds(end)}`
}

export const formatDateTimeSeconds = (time: string) =>
  `${formatDateTime(time)}:${pad(new Date(time).getSeconds())}`

/** 精確到毫秒，用於日誌。 */
export const formatLogTime = (time: string) =>
  `${formatDateTimeSeconds(time)}.${String(new Date(time).getMilliseconds()).padStart(3, '0')}`

/** 倒數，例如 `04:12`、`01:04:36`、`3 天 01:04:36`。 */
export function formatDuration(totalSeconds: number): string {
  const days = Math.floor(totalSeconds / 86_400)
  const hours = Math.floor((totalSeconds % 86_400) / 3600)
  const rest = `${pad(Math.floor((totalSeconds % 3600) / 60))}:${pad(totalSeconds % 60)}`
  if (days > 0) return `${days} 天 ${pad(hours)}:${rest}`
  return hours > 0 ? `${pad(hours)}:${rest}` : rest
}

export function formatSeat(seat: { zone_code: string; row_label: string; seat_number: number }): string {
  return `${seat.zone_code} 區 ${seat.row_label} 排 ${seat.seat_number} 號`
}

/** 相同一排的座位合併，例如 `A 區 26 排 24、25 號`。 */
export function formatSeatRows(
  seats: { zone_code: string; row_label: string; seat_number: number }[],
): string[] {
  const rows = new Map<string, number[]>()
  for (const { zone_code, row_label, seat_number } of seats) {
    const row = `${zone_code} 區 ${row_label} 排`
    rows.set(row, [...(rows.get(row) ?? []), seat_number])
  }
  return [...rows].map(([row, numbers]) => `${row} ${numbers.join('、')} 號`)
}

/** 每筆訂單的上限，同時也是每人每場活動的上限（B9）。只用於畫面，是否超過由後端判斷。 */
export const MAX_SEATS = 4

/** 服務費為票價總和的 5%，四捨五入至整數元。以整數計算，避免浮點數誤差（docs/API.md「訂單」）。 */
export function serviceFee(subtotal: number): number {
  return Math.floor((subtotal * 5 + 50) / 100)
}

/** 例如 `512 bytes`、`3.4 KB`、`1.8 MB`。以 1024 換算，與檔案上限 20MB 的計算方式相同。 */
export function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} bytes`
  const kilobytes = bytes / 1024
  return kilobytes < 1024 ? `${kilobytes.toFixed(1)} KB` : `${(kilobytes / 1024).toFixed(1)} MB`
}
