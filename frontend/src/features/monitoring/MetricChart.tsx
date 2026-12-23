import type { CSSProperties, PointerEvent } from 'react'

import type { MetricList, MetricPoint } from '@/api/types'
import { formatClock } from '@/shared/format'
import ui from '@/shared/ui.module.css'

import { axisMax, type ChartSpec } from './charts'
import { LinePlot, PLOT_LEFT, PLOT_RIGHT } from './LinePlot'
import styles from './MetricChart.module.css'
import type { Gap } from './timeline'

/** 較窄的空白放不下文字。 */
const MIN_LABELED_GAP = 0.3

interface MetricChartProps {
  spec: ChartSpec
  points: MetricPoint[]
  thresholds: MetricList['thresholds']
  gaps: Gap[]
  /** 顯示數值的位置：指標所指的時間，或最新的一筆。 */
  shownIndex: number
  isPointing: boolean
  isAlerting: boolean
  isStale: boolean
  /** 所有圖表一起移動，才能比較同一時間的數值。 */
  onPoint: (index: number | null) => void
}

export function MetricChart(props: MetricChartProps) {
  const { spec, points, gaps, shownIndex, onPoint } = props
  const limit = spec.limit?.read(props.thresholds)
  const lines = spec.lines.map(({ color, read }) => ({ color, values: points.map(read) }))
  const max = axisMax(lines.flatMap(({ values }) => values), limit, spec.ceiling)
  const last = points.length - 1

  const handleMove = (event: PointerEvent<HTMLDivElement>) => {
    const box = event.currentTarget.getBoundingClientRect()
    const ratio = (event.clientX - box.left - PLOT_LEFT) / (box.width - PLOT_LEFT - PLOT_RIGHT)
    onPoint(Math.round(Math.min(1, Math.max(0, ratio)) * last))
  }

  return (
    <section
      className={`${styles.card} ${spec.isWide ? styles.wide : ''} ${props.isAlerting ? styles.alerting : ''}`}
      aria-label={spec.title}
    >
      <div className={styles.header}>
        <div>
          <h2>{spec.title}</h2>
          <span className={`${ui.secondary} ${ui.small}`}>{spec.description}</span>
        </div>
        <div className={`${styles.values} ${ui.number} ${props.isStale ? styles.stale : ''}`}>
          {spec.lines.map(({ name, color, read }) => {
            const point = points[shownIndex]
            const value = point ? read(point) : null
            return (
              <span key={name ?? ''}>
                {name && (
                  <>
                    <i style={{ background: color }} />
                    <span className={`${ui.secondary} ${ui.small}`}>{name}</span>
                  </>
                )}
                <strong>{value === null ? '—' : spec.format(value)}</strong>
              </span>
            )
          })}
        </div>
      </div>
      <div
        className={styles.plot}
        role="img"
        aria-label={`${spec.title}最近的變化`}
        onPointerMove={handleMove}
        onPointerLeave={() => onPoint(null)}
      >
        {gaps.map((gap) => (
          <GapMark key={gap.kind + gap.to} gap={gap} last={last} />
        ))}
        <LinePlot
          lines={lines}
          max={max}
          limit={
            limit === undefined
              ? undefined
              : { value: limit, text: `${spec.limit?.name ?? ''}門檻 ${spec.format(limit)}` }
          }
          formatTick={spec.formatTick ?? spec.format}
        />
        {props.isPointing && <span className={styles.crosshair} style={{ left: position(shownIndex, last) }} />}
      </div>
      <div className={`${styles.times} ${ui.secondary} ${ui.number}`}>
        <span>{points[0] && formatClock(points[0].at)}</span>
        <span>{points[last] && formatClock(points[last].at)}</span>
      </div>
    </section>
  )
}

function GapMark({ gap, last }: { gap: Gap; last: number }) {
  const style: CSSProperties = {
    left: position(gap.from, last),
    right: `calc(100% - ${position(gap.to, last)})`,
  }
  const seconds = gap.to - gap.from + 1
  const isRoomy = seconds > last * MIN_LABELED_GAP
  return (
    <span className={`${styles.gap} ${styles[gap.kind]}`} style={style}>
      {gap.kind === 'leading' && isRoomy && <b>正在累積資料</b>}
      {gap.kind === 'trailing' && <b className={isRoomy ? '' : styles.outside}>{seconds} 秒沒有資料</b>}
    </span>
  )
}

const position = (index: number, last: number) =>
  `calc(${PLOT_LEFT}px + (100% - ${PLOT_LEFT + PLOT_RIGHT}px) * ${last > 0 ? index / last : 0})`
