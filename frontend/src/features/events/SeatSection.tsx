import { Button, Spin } from 'antd'
import { useCallback, useMemo } from 'react'

import type { Zone } from '@/api/types'
import { Legend } from '@/features/seats/map/Legend'
import { SeatMap } from '@/features/seats/map/SeatMap'
import { seatLook, type OwnSeats } from '@/features/seats/seatLook'
import type { SyncStatus } from '@/features/seats/sync/seatSync'
import type { Seats } from '@/features/seats/useSeats'
import { NoticeBox } from '@/shared/errors/NoticeBox'
import ui from '@/shared/ui.module.css'

import styles from './EventPage.module.css'

/** 連線異常時的說明，以及座位圖的透明度。中斷期間仍可下單（B28）。 */
const BANNERS: Partial<Record<SyncStatus, [text: string, opacity: number]>> = {
  reconnecting: [
    '連線中斷，正在重新連線。座位狀態可能不是最新；你仍可下單，結果以系統回覆為準。',
    0.5,
  ],
  resyncing: ['正在重新取得座位狀態，完成後會自動更新。你仍可下單，結果以系統回覆為準。', 0.7],
  delayed: ['座位狀態可能延遲更新。你仍可下單，結果以系統回覆為準。', 1],
}

interface SeatSectionProps {
  zone: Zone
  seats: Seats
  own: OwnSeats
  picked: readonly number[]
  lost: readonly number[]
  isBuyer: boolean
  onSelect: ((seatId: number) => void) | undefined
}

export function SeatSection({ zone, seats, own, picked, lost, isBuyer, onSelect }: SeatSectionProps) {
  const layout = seats.layout?.zones.find((item) => item.zone_code === zone.zone_code)
  const selected = useMemo(() => new Set(picked), [picked])
  const lostSeats = useMemo(() => new Set(lost), [lost])
  const look = useCallback(
    (seatId: number) => seatLook(seatId, seats.states, own, selected),
    [seats.states, own, selected],
  )
  const [banner, opacity] = BANNERS[seats.status] ?? []

  return (
    <section className={`${ui.card} ${styles.map}`} aria-label="座位圖">
      {banner && !seats.layoutError && (
        <div role="status" className={styles.banner}>
          {banner}
        </div>
      )}
      <div className={styles.mapHeader}>
        <h2>{zone.zone_code} 區座位</h2>
        <Legend isBuyer={isBuyer} />
      </div>
      <div className={styles.mapBody} style={{ opacity }}>
        {seats.layoutError ? (
          <div className={ui.stack}>
            <NoticeBox
              notice={{
                tone: 'warning',
                title: '無法取得座位圖',
                body: '你仍可使用系統配位，或稍後再試一次。',
              }}
            />
            <div>
              <Button onClick={seats.retryLayout}>再試一次</Button>
            </div>
          </div>
        ) : !seats.layout ? (
          <div className={styles.mapLoading}>
            <Spin aria-label="載入座位圖" />
          </div>
        ) : !layout || layout.rows.length === 0 ? (
          <p className={ui.secondary}>這個區域還沒有座位。</p>
        ) : (
          // 換區時重置捲動位置
          <SeatMap
            key={zone.zone_code}
            zone={layout}
            price={zone.price}
            look={look}
            lost={lostSeats}
            onSelect={onSelect}
          />
        )}
      </div>
    </section>
  )
}
