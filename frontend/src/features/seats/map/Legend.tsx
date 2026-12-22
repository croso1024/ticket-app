import { useCallback, useRef } from 'react'

import { LOOK_NAMES, type SeatLook } from '../seatLook'
import { drawLegendSeat } from './draw'
import styles from './SeatMap.module.css'
import { useCanvas } from './useCanvas'

const SIDE = 18
const EVERYONE: SeatLook[] = ['available', 'held', 'sold']
const BUYERS: SeatLook[] = ['available', 'selected', 'held', 'sold', 'mine_held', 'mine_paid']

export function Legend({ isBuyer }: { isBuyer: boolean }) {
  return (
    <div className={styles.legend}>
      {(isBuyer ? BUYERS : EVERYONE).map((look) => (
        <span key={look}>
          <LegendSeat look={look} />
          {LOOK_NAMES[look]}
        </span>
      ))}
    </div>
  )
}

function LegendSeat({ look }: { look: SeatLook }) {
  const ref = useRef<HTMLCanvasElement>(null)
  const draw = useCallback((ctx: CanvasRenderingContext2D) => drawLegendSeat(ctx, look, SIDE), [look])
  useCanvas(ref, SIDE, SIDE, draw)
  return <canvas ref={ref} aria-hidden="true" style={{ width: SIDE, height: SIDE }} />
}
