import type { SeatLook } from '../seatLook'
import {
  COLUMN_LABEL_HEIGHT,
  labelStep,
  ROW_LABEL_WIDTH,
  type MapSize,
  type SeatCell,
  type ZoneGrid,
} from './geometry'

interface LookStyle {
  fill?: string
  stroke?: string
  strokeWidth?: number
  /** 佔座位大小的比例，預設為 1。 */
  scale?: number
  mark?: 'slash' | 'check'
  markColor?: string
}

/** 取自設計稿。各種狀態的形狀也不同，不只以顏色區分。 */
const LOOKS: Record<SeatLook, LookStyle> = {
  available: { fill: '#2E6FDB', stroke: '#2E6FDB', strokeWidth: 2 },
  selected: { fill: '#14171F', stroke: '#14171F', strokeWidth: 4, mark: 'check', markColor: '#FFFFFF' },
  held: { fill: '#FFFFFF', stroke: '#8C96A6', strokeWidth: 1.4, mark: 'slash', markColor: '#8C96A6' },
  sold: { fill: '#B4BCC8', scale: 0.44 },
  mine_held: { fill: '#FFFFFF', stroke: '#E8590C', strokeWidth: 3.6, scale: 0.92 },
  mine_paid: { fill: '#E8590C', stroke: '#E8590C', strokeWidth: 3.6, scale: 0.92 },
  unknown: { stroke: '#DDE1E8', strokeWidth: 1 },
}

const SEAT_RATIO = 0.68
const LABEL_COLOR = '#555D6B'
const DARK = '#14171F'
const LOST_COLOR = '#C4210F'
const FONT = "11.5px 'PingFang TC', 'Microsoft JhengHei', 'Noto Sans TC', system-ui, sans-serif"

/** 將相同樣式的座位合併為一次繪製。`x`、`y` 為座位的左上角，`size` 為邊長。 */
function drawSeats(ctx: CanvasRenderingContext2D, look: SeatLook, corners: [number, number][], size: number) {
  const { fill, stroke, strokeWidth = 0, scale = 1, mark, markColor } = LOOKS[look]
  const side = size * scale
  const inset = (size - side) / 2
  ctx.beginPath()
  for (const [x, y] of corners) ctx.rect(x + inset, y + inset, side, side)
  if (fill) {
    ctx.fillStyle = fill
    ctx.fill()
  }
  if (stroke) {
    ctx.strokeStyle = stroke
    ctx.lineWidth = strokeWidth
    ctx.stroke()
  }
  if (!mark || !markColor) return
  ctx.beginPath()
  for (const [x, y] of corners) {
    if (mark === 'slash') {
      ctx.moveTo(x, y + size)
      ctx.lineTo(x + size, y)
    } else {
      ctx.moveTo(x + size * 0.2, y + size * 0.53)
      ctx.lineTo(x + size * 0.42, y + size * 0.75)
      ctx.lineTo(x + size * 0.8, y + size * 0.3)
    }
  }
  ctx.strokeStyle = markColor
  ctx.lineWidth = mark === 'check' ? 2 : 1.4
  ctx.stroke()
}

export interface MapView {
  grid: ZoneGrid
  size: MapSize
  /** 可見範圍的大小與捲動位置。 */
  viewport: { width: number; height: number; scrollLeft: number; scrollTop: number }
  look: (seatId: number) => SeatLook
  /** 剛被其他人鎖定、需要特別標示的座位。 */
  lost: ReadonlySet<number>
  hovered: SeatCell | null
}

/** 只繪製可見的範圍，因此繪製時間不隨座位總數增加。 */
export function drawSeatMap(ctx: CanvasRenderingContext2D, view: MapView): void {
  const { grid, size, viewport, hovered } = view
  const { pitch } = size
  const seatSize = Math.round(pitch * SEAT_RATIO * 2) / 2
  const margin = (pitch - seatSize) / 2
  const left = size.left - viewport.scrollLeft
  const top = COLUMN_LABEL_HEIGHT - viewport.scrollTop

  ctx.clearRect(0, 0, viewport.width, viewport.height)
  ctx.lineJoin = 'round'
  ctx.lineCap = 'round'

  const firstRow = Math.max(0, Math.floor((COLUMN_LABEL_HEIGHT - top) / pitch))
  const lastRow = Math.min(grid.rows.length, Math.ceil((viewport.height - top) / pitch))
  const groups = new Map<SeatLook, [number, number][]>()
  const lost: [number, number][] = []
  for (let row = firstRow; row < lastRow; row++) {
    for (const cell of grid.rows[row] ?? []) {
      const x = left + cell.column * pitch
      if (x + pitch < ROW_LABEL_WIDTH || x > viewport.width) continue
      const y = top + row * pitch
      const look = view.look(cell.seatId)
      const corners = groups.get(look) ?? []
      corners.push([x + margin, y + margin])
      groups.set(look, corners)
      if (view.lost.has(cell.seatId)) lost.push([x, y])
    }
  }
  groups.forEach((corners, look) => drawSeats(ctx, look, corners, seatSize))

  outline(ctx, lost, pitch, LOST_COLOR, 3)
  if (hovered) {
    outline(ctx, [[left + hovered.column * pitch, top + hovered.row * pitch]], pitch, DARK, 2)
  }

  drawLabels(ctx, view, { left, top, firstRow, lastRow })
}

function outline(
  ctx: CanvasRenderingContext2D,
  corners: [number, number][],
  side: number,
  color: string,
  width: number,
) {
  if (corners.length === 0) return
  ctx.beginPath()
  for (const [x, y] of corners) ctx.rect(x, y, side, side)
  ctx.strokeStyle = color
  ctx.lineWidth = width
  ctx.stroke()
}

/** 排的標題緊鄰座位，欄的標題在上方。捲動時固定在邊緣，仍可看見。 */
function drawLabels(
  ctx: CanvasRenderingContext2D,
  { grid, size, viewport, hovered }: MapView,
  origin: { left: number; top: number; firstRow: number; lastRow: number },
) {
  const { pitch } = size
  ctx.fillStyle = '#FFFFFF'
  ctx.fillRect(0, 0, ROW_LABEL_WIDTH - 2, viewport.height)
  ctx.fillRect(0, 0, viewport.width, COLUMN_LABEL_HEIGHT - 2)
  ctx.font = FONT
  ctx.textBaseline = 'middle'

  const labelX = Math.max(ROW_LABEL_WIDTH, origin.left) - 10
  ctx.textAlign = 'right'
  for (let row = origin.firstRow; row < origin.lastRow; row++) {
    const y = origin.top + (row + 0.5) * pitch
    if (y < COLUMN_LABEL_HEIGHT) continue
    drawLabel(ctx, `${grid.rowLabels[row]} 排`, labelX, y, row === hovered?.row)
  }

  if (!grid.columnLabels) return
  const labels = grid.columnLabels
  const step = labelStep(labels, pitch)
  const y = COLUMN_LABEL_HEIGHT / 2
  drawLabel(ctx, '號', labelX, y, false)
  ctx.textAlign = 'center'
  labels.forEach((label, column) => {
    const x = origin.left + (column + 0.5) * pitch
    const isHovered = column === hovered?.column
    const isNearHovered = hovered !== null && Math.abs(column - hovered.column) < step
    if (x < ROW_LABEL_WIDTH || x > viewport.width) return
    if (isHovered || (column % step === 0 && !isNearHovered)) {
      drawLabel(ctx, String(label), x, y, isHovered)
    }
  })
}

function drawLabel(ctx: CanvasRenderingContext2D, text: string, x: number, y: number, isHovered: boolean) {
  const maxWidth = ROW_LABEL_WIDTH - 14
  if (isHovered) {
    const width = Math.min(maxWidth, ctx.measureText(text).width) + 10
    const start = ctx.textAlign === 'center' ? x - width / 2 : x - width + 5
    ctx.fillStyle = DARK
    ctx.beginPath()
    ctx.roundRect(start, y - 9, width, 18, 3)
    ctx.fill()
  }
  ctx.fillStyle = isHovered ? '#FFFFFF' : LABEL_COLOR
  ctx.fillText(text, x, y, maxWidth)
}

/** 圖例使用相同的繪製方式，避免與座位圖不一致。 */
export function drawLegendSeat(ctx: CanvasRenderingContext2D, look: SeatLook, side: number): void {
  ctx.clearRect(0, 0, side, side)
  ctx.lineJoin = 'round'
  ctx.lineCap = 'round'
  drawSeats(ctx, look, [[3, 3]], side - 6)
}
