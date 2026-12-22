import { Button } from 'antd'
import { useState } from 'react'
import { useNavigate } from 'react-router'

import type { EventContent, OrderContent, SaleStatus, Zone } from '@/api/types'
import { canBuy, useUser } from '@/features/auth/session'
import { useOrderPlacement } from '@/features/orders/useOrderPlacement'
import { NoticeBox } from '@/shared/errors/NoticeBox'
import { formatDateTime, formatDuration, formatMoney, MAX_SEATS, serviceFee } from '@/shared/format'
import { secondsUntil, useServerClock } from '@/shared/time/serverClock'
import ui from '@/shared/ui.module.css'

import { PurchaseError } from './PurchaseError'
import styles from './PurchasePanel.module.css'

interface PurchasePanelProps {
  event: EventContent
  phase: SaleStatus
  offset: number
  zone: Zone
  /** 占用額度的訂單，尚未取得時為 `undefined`。 */
  orders: OrderContent[] | undefined
}

export function PurchasePanel(props: PurchasePanelProps) {
  const user = useUser()
  return (
    <section className={`${ui.card} ${ui.stack} ${styles.panel}`} aria-label="購票">
      {!canBuy(user) ? (
        <Message title="僅供瀏覽" body="你的帳號可以查看座位與報表，不能購票。" />
      ) : props.phase === 'on_sale' ? (
        <OrderForm {...props} />
      ) : (
        <ClosedMessage {...props} />
      )}
    </section>
  )
}

function Message({ title, body }: { title: string; body: string }) {
  return (
    <div>
      <h2>{title}</h2>
      <p>{body}</p>
    </div>
  )
}

function ClosedMessage({ event, phase, offset }: PurchasePanelProps) {
  switch (phase) {
    case 'not_started':
      return (
        <div>
          <h2>距離開賣</h2>
          <SaleCountdown startsAt={event.sale_starts_at} offset={offset} />
          <p>
            現在可以先查看區域與票價。{formatDateTime(event.sale_starts_at)}{' '}
            開賣時會自動開放選位，不需要重新整理。
          </p>
        </div>
      )
    case 'not_published':
      return <Message title="活動尚未發布" body="發布後才能購票。" />
    default:
      return <Message title="售票已結束" body="已鎖定的座位仍可在保留期限內付款或取消。" />
  }
}

function SaleCountdown({ startsAt, offset }: { startsAt: string; offset: number }) {
  const seconds = useServerClock(offset, (now) => secondsUntil(startsAt, now))
  return (
    <div role="timer" className={`${styles.countdown} ${ui.number}`}>
      {formatDuration(seconds)}
    </div>
  )
}

function OrderForm({ event, zone, orders }: PurchasePanelProps) {
  const navigate = useNavigate()
  const placement = useOrderPlacement(event.id)
  const [quantity, setQuantity] = useState(2)

  // 是否超過上限由後端判斷，尚未取得訂單時不阻擋購票（B29）
  const used = orders?.flatMap((order) => order.items).length ?? 0
  const room = Math.max(0, MAX_SEATS - used)
  const count = Math.min(quantity, room)

  return (
    <>
      <div className={ui.between}>
        <span>區域</span>
        <strong>
          {zone.zone_code} 區，{formatMoney(zone.price)}
        </strong>
      </div>
      <div className={ui.between}>
        <span>張數</span>
        <div className={styles.quantities} role="group" aria-label="張數">
          {Array.from({ length: MAX_SEATS }, (_, index) => index + 1).map((value) => (
            <button
              key={value}
              type="button"
              aria-pressed={value === count}
              disabled={value > room || placement.isPending}
              onClick={() => setQuantity(value)}
            >
              {value}
            </button>
          ))}
        </div>
      </div>
      <p className={`${ui.secondary} ${ui.small}`}>
        系統會在此區域挑選座位，不保證連號。張數不足時不會鎖定任何座位。
      </p>
      <Summary subtotal={count * zone.price} />
      {placement.isConfirming && (
        <NoticeBox
          notice={{
            tone: 'info',
            title: '正在確認下單結果',
            body: '系統會自動再次確認，請不要離開此頁。',
          }}
        />
      )}
      {placement.error && placement.variables && (
        <PurchaseError error={placement.error} event={event} selection={placement.variables} />
      )}
      <Button
        type="primary"
        size="large"
        block
        disabled={count === 0}
        loading={placement.isPending}
        onClick={() =>
          placement.mutate(
            { zone_code: zone.zone_code, quantity: count },
            { onSuccess: (order) => void navigate(`/orders/${order.id}`) },
          )
        }
      >
        {room === 0 ? '已達購票上限' : `鎖定 ${count} 個座位`}
      </Button>
      <p className={`${ui.secondary} ${ui.small}`}>按下鎖定後，座位會為你保留一段時間，請在期限內付款。</p>
      <Quota used={used} current={count} isKnown={orders !== undefined} />
    </>
  )
}

function Summary({ subtotal }: { subtotal: number }) {
  const fee = serviceFee(subtotal)
  return (
    <div className={`${styles.sum} ${ui.number}`}>
      <div className={ui.between}>
        <span className={ui.secondary}>票價</span>
        <span>{formatMoney(subtotal)}</span>
      </div>
      <div className={ui.between}>
        <span className={ui.secondary}>服務費 5%</span>
        <span>{formatMoney(fee)}</span>
      </div>
      <div className={ui.between}>
        <strong>總計</strong>
        <strong className={styles.total}>{formatMoney(subtotal + fee)}</strong>
      </div>
    </div>
  )
}

function Quota({ used, current, isKnown }: { used: number; current: number; isKnown: boolean }) {
  return (
    <div className={styles.quota}>
      <div className={ui.between}>
        <span>此活動的購票額度</span>
        <strong className={ui.number}>
          {isKnown ? `已用 ${used}` : '尚未取得已用張數'}，本次 {current}
        </strong>
      </div>
      <div className={styles.blocks} aria-hidden="true">
        {Array.from({ length: MAX_SEATS }, (_, index) => (
          <span
            key={index}
            className={index < used ? styles.used : index < used + current ? styles.current : ''}
          />
        ))}
      </div>
      <span className={`${ui.secondary} ${ui.small}`}>
        每人最多 {MAX_SEATS} 張，鎖定中的座位也計入。
      </span>
    </div>
  )
}
