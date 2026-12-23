import { CheckOutlined, ClockCircleOutlined, WarningOutlined } from '@ant-design/icons'
import { useQuery } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'

import { hasCode } from '@/api/errors'
import type { Alert, MetricList, MetricPoint } from '@/api/types'
import { PageError, PageLoading } from '@/shared/PageState'
import { formatClock } from '@/shared/format'
import { clockOffset, useServerClock } from '@/shared/time/serverClock'
import ui from '@/shared/ui.module.css'

import { AlertPanel } from './AlertPanel'
import { mainImpact } from './alertText'
import { CHARTS } from './charts'
import { MetricChart } from './MetricChart'
import styles from './MonitorPage.module.css'
import { alertsQuery, metricsQuery } from './queries'
import {
  dataAge,
  extendToNow,
  findGaps,
  isWarmingUp,
  latestIndex,
  STALE_AFTER_SECONDS,
} from './timeline'

/** 每秒更新的系統指標與告警（M1～M4）。由路由動態載入，因此使用 default export。 */
export default function MonitorPage() {
  const metrics = useQuery(metricsQuery)
  const alerts = useQuery(alertsQuery)
  const error = metrics.error ?? alerts.error

  // 已不是 Admin 時不保留先前的資料
  if (hasCode(error, 'forbidden')) return <PageError error={error} />
  if (metrics.data === undefined || alerts.data === undefined) {
    if (error === null) return <PageLoading />
    const retry = () => void Promise.all([metrics.refetch(), alerts.refetch()])
    return <PageError error={error} onRetry={retry} />
  }
  return (
    <Dashboard
      metrics={metrics.data}
      offset={clockOffset(metrics.data.server_time, metrics.dataUpdatedAt)}
      alertsUpdatedAt={alerts.dataUpdatedAt}
      {...alerts.data}
    />
  )
}

interface DashboardProps {
  metrics: MetricList
  /** 伺服器時間與這台電腦的差距。 */
  offset: number
  alertsUpdatedAt: number
  active: Alert[]
  hasMoreActive: boolean
  resolved: Alert[]
}

function Dashboard({ metrics, offset, alertsUpdatedAt, active, hasMoreActive, resolved }: DashboardProps) {
  const [pointedIndex, setPointedIndex] = useState<number | null>(null)
  const metricsAge = useServerClock(offset, (now) => dataAge(metrics.items, now) ?? 0)
  const alertsAge = useServerClock(0, (now) => Math.floor((now - alertsUpdatedAt) / 1000))
  // 告警沒有更新時也不可顯示為正常
  const age = Math.max(metricsAge, alertsAge)
  const isStale = age > STALE_AFTER_SECONDS

  const points =
    metricsAge > STALE_AFTER_SECONDS ? extendToNow(metrics.items, metricsAge) : metrics.items
  const gaps = findGaps(points)
  const shownIndex = pointedIndex ?? latestIndex(points)
  const shown = points[shownIndex]
  const status = describeStatus(points, isStale ? age : null, active, hasMoreActive)

  return (
    <main className={ui.page}>
      <div className={`${styles.status} ${styles[status.tone]}`}>
        <div role="status" className={styles.title}>
          {status.icon}
          <h1>{status.title}</h1>
        </div>
        <span className={ui.number}>
          {pointedIndex === null
            ? `最近 5 分鐘，每秒更新，最後更新 ${shown ? formatClock(shown.at) : '—'}`
            : `指向的時間 ${shown ? formatClock(shown.at) : '—'}`}
        </span>
      </div>
      <div className={styles.columns}>
        <div className={styles.charts}>
          {CHARTS.map((spec) => (
            <MetricChart
              key={spec.title}
              spec={spec}
              points={points}
              thresholds={metrics.thresholds}
              gaps={gaps}
              shownIndex={shownIndex}
              isPointing={pointedIndex !== null}
              isAlerting={active.some(({ rule }) => rule === spec.rule)}
              isStale={isStale}
              onPoint={setPointedIndex}
            />
          ))}
        </div>
        <AlertPanel active={active} resolved={resolved} />
      </div>
    </main>
  )
}

interface Status {
  tone: 'normal' | 'alerting' | 'stale' | 'warmingUp'
  icon: ReactNode
  title: string
}

/** 依重要性判斷。資料中斷時，其他狀態都可能已經過時。 */
function describeStatus(
  points: MetricPoint[],
  staleSeconds: number | null,
  active: Alert[],
  hasMoreActive: boolean,
): Status {
  if (latestIndex(points) === -1) {
    return {
      tone: 'stale',
      icon: <WarningOutlined aria-hidden />,
      title: '監控資料中斷，最近 5 分鐘沒有任何資料',
    }
  }
  if (staleSeconds !== null) {
    return {
      tone: 'stale',
      icon: <WarningOutlined aria-hidden />,
      title: `監控資料中斷，以下是 ${staleSeconds} 秒前的數值`,
    }
  }
  if (active.length > 0) {
    return {
      tone: 'alerting',
      icon: <WarningOutlined aria-hidden />,
      title: `${active.length}${hasMoreActive ? '+' : ''} 項告警進行中：${mainImpact(active)}`,
    }
  }
  if (isWarmingUp(points)) {
    return { tone: 'warmingUp', icon: <ClockCircleOutlined aria-hidden />, title: '系統剛啟動，正在累積資料' }
  }
  return { tone: 'normal', icon: <CheckOutlined aria-hidden />, title: '系統正常，沒有告警' }
}
