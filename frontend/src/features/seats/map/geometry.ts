import type { SeatLayout } from '@/api/types'

export type ZoneLayout = SeatLayout['zones'][number]

export interface SeatCell {
  seatId: number
  rowLabel: string
  seatNumber: number
  row: number
  column: number
}

/** 一個區域中每個座位的位置，以排與欄表示，與畫面大小無關。 */
export interface ZoneGrid {
  rowLabels: string[]
  columnCount: number
  /** 每欄的座位號碼。各排的號碼無法對齊時為 `null`，不顯示欄的標題。 */
  columnLabels: number[] | null
  /** 每排的座位，依欄排序。 */
  rows: SeatCell[][]
}

/** 對齊號碼後，欄數最多可為最長一排的幾倍。超過代表各排的號碼幾乎不重疊。 */
const MAX_ALIGNED_RATIO = 1.5

/**
 * 相同號碼的座位放在同一欄，因此較短或缺號的排會留下空位。
 *
 * 每排的號碼可能完全不同（例如第 2 排由 41 號開始），對齊會產生大片空白，此時改為每排置中。
 */
export function createGrid(zone: ZoneLayout): ZoneGrid {
  const numbers = [
    ...new Set(zone.rows.flatMap((row) => row.seats.map((seat) => seat.seat_number))),
  ].sort((a, b) => a - b)
  const longest = zone.rows.reduce((max, row) => Math.max(max, row.seats.length), 0)
  const isAligned = numbers.length <= longest * MAX_ALIGNED_RATIO
  const columnOf = new Map(numbers.map((number, column) => [number, column]))

  return {
    rowLabels: zone.rows.map((row) => row.row_label),
    columnCount: isAligned ? numbers.length : longest,
    columnLabels: isAligned ? numbers : null,
    rows: zone.rows.map(({ row_label, seats }, row) => {
      const start = Math.floor((longest - seats.length) / 2)
      return seats.map(({ seat_id, seat_number }, index) => ({
        seatId: seat_id,
        rowLabel: row_label,
        seatNumber: seat_number,
        row,
        column: isAligned ? (columnOf.get(seat_number) ?? 0) : start + index,
      }))
    }),
  }
}

/** 排的標題寬度與欄的標題高度。 */
export const ROW_LABEL_WIDTH = 56
export const COLUMN_LABEL_HEIGHT = 26
const PADDING = 12
const MAX_PITCH = 24
/** 再小就難以點選，因此改為捲動。 */
const MIN_PITCH = 14

export interface MapSize {
  /** 相鄰座位的距離。 */
  pitch: number
  /** 第一欄的左側。 */
  left: number
  width: number
  height: number
}

export function measureMap(grid: ZoneGrid, availableWidth: number): MapSize {
  const columns = Math.max(1, grid.columnCount)
  const room = availableWidth - ROW_LABEL_WIDTH - PADDING
  const pitch = Math.min(MAX_PITCH, Math.max(MIN_PITCH, room / columns))
  const seatsWidth = pitch * columns
  return {
    pitch,
    left: ROW_LABEL_WIDTH + Math.max(0, (room - seatsWidth) / 2),
    width: Math.max(availableWidth, ROW_LABEL_WIDTH + seatsWidth + PADDING),
    height: COLUMN_LABEL_HEIGHT + grid.rowLabels.length * pitch + PADDING,
  }
}

/** 某一排的上緣。 */
export const rowTop = (size: MapSize, row: number) => COLUMN_LABEL_HEIGHT + row * size.pitch

/** 某個位置的座位，座標以整張圖的左上角為原點。沒有座位時為 `null`。 */
export function seatAt(grid: ZoneGrid, size: MapSize, x: number, y: number): SeatCell | null {
  const column = Math.floor((x - size.left) / size.pitch)
  const row = Math.floor((y - COLUMN_LABEL_HEIGHT) / size.pitch)
  return grid.rows[row]?.find((cell) => cell.column === column) ?? null
}

/** 欄的標題每隔幾欄顯示一次，避免文字重疊。 */
export function labelStep(labels: readonly number[], pitch: number): number {
  const digits = String(labels.at(-1) ?? 0).length
  const needed = (digits * 7 + 6) / pitch
  return [1, 2, 5, 10, 20, 50].find((step) => step >= needed) ?? 100
}
