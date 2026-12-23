import type { Alert } from '@/api/types'
import { formatClock, formatDateTimeSeconds, formatPeriod } from '@/shared/format'
import ui from '@/shared/ui.module.css'

import { alertBody, alertTitle, resolvedTitle } from './alertText'
import styles from './AlertPanel.module.css'

export function AlertPanel({ active, resolved }: { active: Alert[]; resolved: Alert[] }) {
  return (
    <aside className={styles.panel} aria-label="告警">
      <h2>告警</h2>
      {active.length === 0 && <p>目前沒有進行中的告警。</p>}
      {active.length > 0 && (
        <ul className={styles.active}>
          {active.map((alert) => (
            <li key={alert.id}>
              <div className={ui.between}>
                <strong>{alertTitle(alert)}</strong>
                <span className={ui.number}>{formatStart(alert.started_at)} 開始</span>
              </div>
              <span>{alertBody(alert)}</span>
            </li>
          ))}
        </ul>
      )}
      <h3>已結束的告警</h3>
      {resolved.length === 0 && <p className={ui.secondary}>沒有已結束的告警。</p>}
      <ul>
        {resolved.map((alert) => (
          <li key={alert.id} className={styles.resolved}>
            <span>{resolvedTitle(alert)}</span>
            <span className={`${ui.secondary} ${ui.small} ${ui.number}`}>
              {alert.resolved_at && formatPeriod(alert.started_at, alert.resolved_at)}
            </span>
          </li>
        ))}
      </ul>
    </aside>
  )
}

/** 持續超過一天的告警加上日期。 */
function formatStart(time: string): string {
  const isToday = new Date(time).toDateString() === new Date().toDateString()
  return isToday ? formatClock(time) : formatDateTimeSeconds(time)
}
