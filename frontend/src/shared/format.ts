export const formatNumber = (value: number) => value.toLocaleString('en-US')
export const formatMoney = (value: number) => `NT$${formatNumber(value)}`

const pad = (value: number) => String(value).padStart(2, '0')

/** 使用者所在時區的時間，例如 `12/24 12:00`。不是今年時加上年份。 */
export function formatDateTime(time: string): string {
  const date = new Date(time)
  const year = date.getFullYear() === new Date().getFullYear() ? '' : `${date.getFullYear()}/`
  return `${year}${pad(date.getMonth() + 1)}/${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}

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

/** 每筆訂單的上限，同時也是每人每場活動的上限（B9）。只用於畫面，是否超過由後端判斷。 */
export const MAX_SEATS = 4

/** 服務費為票價總和的 5%，四捨五入至整數元。以整數計算，避免浮點數誤差（docs/API.md「訂單」）。 */
export function serviceFee(subtotal: number): number {
  return Math.floor((subtotal * 5 + 50) / 100)
}
