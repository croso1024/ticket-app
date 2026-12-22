import type { Zone } from '@/api/types'
import type { ZoneCount } from '@/features/seats/useSeats'
import { formatMoney, formatNumber } from '@/shared/format'
import ui from '@/shared/ui.module.css'

import styles from './EventPage.module.css'

interface ZoneCardsProps {
  zones: Zone[]
  selected: Zone | undefined
  counts: ReadonlyMap<string, ZoneCount> | null
  onSelect: (zoneCode: string) => void
}

export function ZoneCards({ zones, selected, counts, onSelect }: ZoneCardsProps) {
  return (
    <div className={styles.zones}>
      {zones.map((zone) => {
        const count = counts?.get(zone.zone_code)
        return (
          <button
            key={zone.zone_code}
            type="button"
            className={styles.zone}
            aria-pressed={zone === selected}
            onClick={() => onSelect(zone.zone_code)}
          >
            <span className={ui.between}>
              <strong>{zone.zone_code} 區</strong>
              <span className={ui.number}>{formatMoney(zone.price)}</span>
            </span>
            {count && count.total > 0 && <SeatCount count={count} />}
          </button>
        )
      })}
    </div>
  )
}

function SeatCount({ count }: { count: ZoneCount }) {
  const percent = (value: number) => (value / count.total) * 100
  return (
    <>
      <span className={`${ui.between} ${ui.number}`}>
        {/* 無條件捨去，還有座位時不會顯示 100% */}
        <strong>{Math.floor(percent(count.sold))}% 已售出</strong>
        <span className={`${ui.secondary} ${ui.small}`}>
          {formatNumber(count.sold)}／{formatNumber(count.total)}
        </span>
      </span>
      <span aria-hidden="true" className={styles.track}>
        <span style={{ width: `${percent(count.sold)}%`, background: '#3C4452' }} />
        <span style={{ width: `${percent(count.held)}%`, background: '#A3ADBC' }} />
      </span>
      <span className={`${ui.secondary} ${ui.small} ${ui.number}`}>
        可購買 {formatNumber(count.available)}，鎖定中 {formatNumber(count.held)}
      </span>
    </>
  )
}
