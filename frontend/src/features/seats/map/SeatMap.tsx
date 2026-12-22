import { useCallback, useLayoutEffect, useMemo, useRef, useState, type MouseEvent } from 'react'

import { formatMoney, formatSeat } from '@/shared/format'

import { LOOK_NAMES, type SeatLook } from '../seatLook'
import { drawSeatMap } from './draw'
import { createGrid, measureMap, rowTop, seatAt, type SeatCell, type ZoneLayout } from './geometry'
import styles from './SeatMap.module.css'
import { useCanvas } from './useCanvas'

const MAX_HEIGHT = 760
const TOOLTIP_WIDTH = 176
const TOOLTIP_HEIGHT = 56

interface SeatMapProps {
  zone: ZoneLayout
  price: number
  look: (seatId: number) => SeatLook
  lost: ReadonlySet<number>
  /** 不可選位時為 `undefined`。 */
  onSelect?: (seatId: number) => void
}

export function SeatMap({ zone, price, look, lost, onSelect }: SeatMapProps) {
  const scroller = useRef<HTMLDivElement>(null)
  const canvas = useRef<HTMLCanvasElement>(null)
  const [width, setWidth] = useState(0)
  const [scroll, setScroll] = useState({ scrollLeft: 0, scrollTop: 0 })
  const [hovered, setHovered] = useState<SeatCell | null>(null)

  useLayoutEffect(() => {
    const element = scroller.current
    if (!element) return
    const measure = () => setWidth(element.clientWidth)
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(element)
    return () => observer.disconnect()
  }, [])

  const grid = useMemo(() => createGrid(zone), [zone])
  const size = useMemo(() => measureMap(grid, width), [grid, width])
  const height = Math.min(size.height, MAX_HEIGHT)
  const draw = useCallback(
    (ctx: CanvasRenderingContext2D) =>
      drawSeatMap(ctx, { grid, size, viewport: { width, height, ...scroll }, look, lost, hovered }),
    [grid, size, width, height, scroll, look, lost, hovered],
  )
  useCanvas(canvas, width, height, draw)

  const cellFrom = (event: MouseEvent<HTMLCanvasElement>): SeatCell | null => {
    const bounds = event.currentTarget.getBoundingClientRect()
    return seatAt(
      grid,
      size,
      event.clientX - bounds.left + scroll.scrollLeft,
      event.clientY - bounds.top + scroll.scrollTop,
    )
  }
  const hoveredLook = hovered && look(hovered.seatId)
  const isSelectable = hoveredLook === 'available' || hoveredLook === 'selected'

  return (
    <div
      ref={scroller}
      className={styles.scroller}
      onScroll={({ currentTarget: { scrollLeft, scrollTop } }) => {
        setScroll({ scrollLeft, scrollTop })
        setHovered(null)
      }}
    >
      <div style={{ width: size.width, height: size.height }}>
        <canvas
          ref={canvas}
          role="img"
          aria-label={`${zone.zone_code} 區座位圖`}
          className={`${styles.canvas} ${onSelect && isSelectable ? styles.selectable : ''}`}
          style={{ width, height }}
          onMouseMove={(event) => setHovered(cellFrom(event))}
          onMouseLeave={() => setHovered(null)}
          onClick={(event) => {
            const cell = cellFrom(event)
            if (cell) onSelect?.(cell.seatId)
          }}
        />
        {hovered && hoveredLook && (
          <div className={styles.tooltip} style={tooltipPosition(hovered)}>
            <strong>
              {formatSeat({
                zone_code: zone.zone_code,
                row_label: hovered.rowLabel,
                seat_number: hovered.seatNumber,
              })}
            </strong>
            {LOOK_NAMES[hoveredLook]}，{formatMoney(price)}
          </div>
        )}
      </div>
    </div>
  )

  /** 顯示在座位上方；靠近上緣時改為下方。左右不超出可見範圍。 */
  function tooltipPosition(cell: SeatCell) {
    const center = size.left + (cell.column + 0.5) * size.pitch
    const seatTop = rowTop(size, cell.row)
    const min = scroll.scrollLeft + 4
    const max = scroll.scrollLeft + width - TOOLTIP_WIDTH - 4
    const above = seatTop - TOOLTIP_HEIGHT - 8
    return {
      minWidth: TOOLTIP_WIDTH - 28,
      left: Math.max(min, Math.min(max, center - TOOLTIP_WIDTH / 2)),
      top: above >= scroll.scrollTop ? above : seatTop + size.pitch + 8,
    }
  }
}
