import { LineChart } from 'echarts/charts'
import { GridComponent, MarkLineComponent } from 'echarts/components'
import * as echarts from 'echarts/core'
import { SVGRenderer } from 'echarts/renderers'
import { useEffect, useRef } from 'react'

import styles from './MetricChart.module.css'

echarts.use([LineChart, GridComponent, MarkLineComponent, SVGRenderer])

/** 繪圖區左右的留白。疊加在圖表上的元素以此計算位置，見 MetricChart。 */
export const PLOT_LEFT = 52
export const PLOT_RIGHT = 6

export interface PlotLine {
  color: string
  values: (number | null)[]
}

interface LinePlotProps {
  lines: PlotLine[]
  max: number
  limit?: { value: number; text: string }
  formatTick: (value: number) => string
}

/** 折線圖。只負責繪製，數值與指標的位置由 MetricChart 顯示。 */
export function LinePlot({ lines, max, limit, formatTick }: LinePlotProps) {
  const container = useRef<HTMLDivElement>(null)
  const chart = useRef<echarts.ECharts>(null)

  useEffect(() => {
    if (container.current === null) return
    const instance = echarts.init(container.current, null, { renderer: 'svg' })
    chart.current = instance
    const observer = new ResizeObserver(() => instance.resize())
    observer.observe(container.current)
    return () => {
      observer.disconnect()
      instance.dispose()
    }
  }, [])

  useEffect(() => {
    chart.current?.setOption({
      animation: false,
      textStyle: { fontFamily: 'inherit' },
      grid: { left: PLOT_LEFT, right: PLOT_RIGHT, top: 12, bottom: 8 },
      xAxis: { type: 'value', show: false, min: 0, max: Math.max(1, (lines[0]?.values.length ?? 0) - 1) },
      yAxis: {
        type: 'value',
        min: 0,
        max,
        interval: max / 2,
        axisLine: { show: false },
        axisTick: { show: false },
        axisLabel: { formatter: formatTick, color: '#555D6B', fontSize: 12 },
        splitLine: { lineStyle: { color: '#E1E5EB' } },
      },
      series: lines.map(({ color, values }, index) => ({
        type: 'line',
        silent: true,
        symbol: 'none',
        lineStyle: { color, width: 2, join: 'round', cap: 'round' },
        itemStyle: { color },
        data: values.map((value, i) => ({ value: [i, value], ...(isIsolated(values, i) && DOT) })),
        markLine: {
          silent: true,
          symbol: 'none',
          lineStyle: { color: '#555D6B', width: 1.5, type: [6, 4] },
          label: { position: 'insideStartTop', color: '#3C4452', fontSize: 12, formatter: limit?.text },
          data: index === 0 && limit ? [{ yAxis: limit.value }] : [],
        },
      })),
    })
  }, [lines, max, limit, formatTick])

  return <div ref={container} className={styles.canvas} />
}

/** 前後都沒有數值時畫不出線，流量很低時會看不到。 */
const DOT = { symbol: 'circle', symbolSize: 4 }

function isIsolated(values: readonly (number | null)[], i: number): boolean {
  return values[i] !== null && (values[i - 1] ?? null) === null && (values[i + 1] ?? null) === null
}
