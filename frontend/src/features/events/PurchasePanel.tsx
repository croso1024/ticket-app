import { CloseOutlined } from '@ant-design/icons'
import { Button } from 'antd'
import { useState } from 'react'

import { hasCode } from '@/api/errors'
import type { SeatSelection } from '@/api/orders'
import type { EventContent, OrderContent, SaleStatus, Zone } from '@/api/types'
import { canBuy, useUser } from '@/features/auth/session'
import type { OrderPlacement } from '@/features/orders/useOrderPlacement'
import type { SeatName, ZoneCount } from '@/features/seats/useSeats'
import { NoticeBox } from '@/shared/errors/NoticeBox'
import {
  formatDateTime,
  formatDuration,
  formatMoney,
  formatNumber,
  formatSeat,
  MAX_SEATS,
  serviceFee,
} from '@/shared/format'
import { secondsUntil, useServerClock } from '@/shared/time/serverClock'
import ui from '@/shared/ui.module.css'

import { namesOf, PurchaseError } from './PurchaseError'
import styles from './PurchasePanel.module.css'
import type { SeatPicks } from './useSeatPicks'

export type PurchaseMode = 'pick' | 'auto'

export interface PurchasePanelProps {
  event: EventContent
  phase: SaleStatus
  offset: number
  zone: Zone
  orders: OrderContent[] | undefined
  mode: PurchaseMode
  onModeChange: (mode: PurchaseMode) => void
  /** 所有座位都不可購買時的座位數，其他情況為 `null`。 */
  soldOut: ZoneCount | null
  seatNames: ReadonlyMap<number, SeatName>
  picks: SeatPicks
  placement: OrderPlacement
  onOrder: (selection: SeatSelection) => void
}

export function PurchasePanel(props: PurchasePanelProps) {
  const user = useUser()
  return (
    <section className={`${ui.card} ${ui.stack} ${styles.panel}`} aria-label="購票">
      {canBuy(user) ? (
        <BuyerPanel {...props} />
      ) : (
        <Message title="僅供瀏覽" body="你的帳號可以查看座位與報表，不能購票。" />
      )}
    </section>
  )
}

function BuyerPanel(props: PurchasePanelProps) {
  const { event, phase, soldOut, seatNames, placement } = props
  // 下單進行中時保留表單：最後一個座位可能正是由這次下單取得。結果不明時也要能再次確認
  const isOpen = phase === 'on_sale' && soldOut === null
  if (isOpen || placement.isUnresolved) return <OrderForm {...props} />
  return (
    <>
      {phase === 'on_sale' ? <SoldOutMessage held={soldOut?.held ?? 0} /> : <ClosedMessage {...props} />}
      {placement.error && placement.variables && (
        <PurchaseError
          error={placement.error}
          event={event}
          selection={placement.variables}
          seatNames={seatNames}
        />
      )}
    </>
  )
}

function SoldOutMessage({ held }: { held: number }) {
  return (
    <Message
      title="目前沒有可購買的座位"
      body={
        held > 0
          ? `仍有 ${formatNumber(held)} 個座位鎖定中。未付款的座位會自動回到座位圖，可留在此頁等候。`
          : '所有座位都已售出。若有人取消訂單，座位會自動回到座位圖。'
      }
    />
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

function OrderForm(props: PurchasePanelProps) {
  const { event, zone, orders, mode, onModeChange, seatNames, picks, placement, onOrder } = props
  const [quantity, setQuantity] = useState(2)

  // 是否超過上限由後端判斷，尚未取得訂單時不阻擋購票（B29）
  const { used, room } = quotaOf(orders)
  const prices = new Map(event.zones.map((item) => [item.zone_code, item.price]))
  const autoCount = Math.min(quantity, room)
  const count = mode === 'pick' ? picks.picked.length : autoCount
  const subtotal =
    mode === 'pick'
      ? picks.picked.reduce((sum, id) => sum + (prices.get(seatNames.get(id)?.zone_code ?? '') ?? 0), 0)
      : autoCount * zone.price

  const submit = () =>
    onOrder(
      mode === 'pick'
        ? { seat_ids: [...picks.picked] }
        : { zone_code: zone.zone_code, quantity: autoCount },
    )
  // 座位不足的說明只適用於當時的選位方式。其他錯誤與選位方式無關，例如結果不明時仍須再次確認
  const isForOtherMode =
    hasCode(placement.error, 'seats_unavailable') &&
    placement.variables !== undefined &&
    'seat_ids' in placement.variables !== (mode === 'pick')
  const error = isForOtherMode ? null : placement.error
  // 系統配位不使用選取的座位；下單失敗的說明已包含被鎖定的座位時，不重複顯示
  const lostNames = mode === 'pick' && !error ? namesOf(picks.lost, seatNames) : []

  return (
    <>
      <div className={styles.modes} role="group" aria-label="選位方式">
        {(['pick', 'auto'] as const).map((value) => (
          <button
            key={value}
            type="button"
            aria-pressed={mode === value}
            disabled={placement.isPending}
            onClick={() => onModeChange(value)}
          >
            {value === 'pick' ? '自己選位' : '系統配位'}
          </button>
        ))}
      </div>
      {mode === 'pick' ? (
        <PickedSeats {...props} prices={prices} />
      ) : (
        <AutoForm
          zone={zone}
          count={autoCount}
          room={room}
          isDisabled={placement.isPending}
          onChange={setQuantity}
        />
      )}
      <Summary subtotal={subtotal} />
      {placement.isConfirming && (
        <NoticeBox
          notice={{
            tone: 'info',
            title: '正在確認下單結果',
            body: '系統會自動再次確認，請不要離開此頁。',
          }}
        />
      )}
      {lostNames.length > 0 && (
        <NoticeBox
          notice={{
            tone: 'error',
            title: '座位剛被其他人鎖定',
            body: `${lostNames.join('、')}已取消選取，請重新選擇。`,
          }}
        />
      )}
      {error && placement.variables && (
        <PurchaseError
          error={error}
          event={event}
          selection={placement.variables}
          seatNames={seatNames}
        />
      )}
      <Button
        type="primary"
        size="large"
        block
        disabled={count === 0 || room === 0}
        loading={placement.isPending}
        onClick={submit}
      >
        {room === 0 ? '已達購票上限' : count === 0 ? '請先選擇座位' : `鎖定 ${count} 個座位`}
      </Button>
      <p className={`${ui.secondary} ${ui.small}`}>
        {mode === 'pick' && '點選座位只是暫時標記。'}
        按下鎖定後，座位才會為你保留一段時間，請在期限內付款。
      </p>
      <Quota used={used} current={count} isKnown={orders !== undefined} />
    </>
  )
}

export function quotaOf(orders: OrderContent[] | undefined) {
  const used = orders?.flatMap((order) => order.items).length ?? 0
  return { used, room: Math.max(0, MAX_SEATS - used) }
}

function PickedSeats({
  seatNames,
  picks,
  placement,
  prices,
}: PurchasePanelProps & { prices: ReadonlyMap<string, number> }) {
  if (picks.picked.length === 0) {
    return <p className={ui.secondary}>在座位圖上點選藍色座位。</p>
  }
  return (
    <ul className={styles.picked}>
      {picks.picked.map((id) => {
        const seat = seatNames.get(id)
        if (!seat) return null
        return (
          <li key={id}>
            <span>{formatSeat(seat)}</span>
            <span className={ui.number}>{formatMoney(prices.get(seat.zone_code) ?? 0)}</span>
            <Button
              type="text"
              icon={<CloseOutlined />}
              aria-label={`移除 ${formatSeat(seat)}`}
              disabled={placement.isPending}
              onClick={() => picks.toggle(id)}
            />
          </li>
        )
      })}
    </ul>
  )
}

interface AutoFormProps {
  zone: Zone
  count: number
  room: number
  isDisabled: boolean
  onChange: (quantity: number) => void
}

function AutoForm({ zone, count, room, isDisabled, onChange }: AutoFormProps) {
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
              disabled={value > room || isDisabled}
              onClick={() => onChange(value)}
            >
              {value}
            </button>
          ))}
        </div>
      </div>
      <p className={`${ui.secondary} ${ui.small}`}>
        系統會在此區域挑選座位，不保證連號。張數不足時不會鎖定任何座位。
      </p>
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
