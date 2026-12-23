import { Button } from 'antd'
import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router'

import { hasCode } from '@/api/errors'
import type { Order, OrderStatus } from '@/api/types'
import { isAdmin, useUser } from '@/features/auth/session'
import { ErrorNotice, NoticeBox } from '@/shared/errors/NoticeBox'
import { formatDuration, formatMoney } from '@/shared/format'
import { secondsUntil, useServerClock } from '@/shared/time/serverClock'
import ui from '@/shared/ui.module.css'

import styles from './OrderPanel.module.css'
import { orderScene, stateOf } from './orderState'
import { PAYMENT_COMPLETED, useCancelOrder, useRefreshOrder, useStartPayment } from './queries'
import { adminCancelQuestion, adminSceneView, cancelQuestion, sceneView } from './sceneView'

const ICONS = {
  clock: 'M12 6.5v6l3.6 2.2',
  cross: 'M8 8l8 8M16 8l-8 8',
  check: 'M7 12.5l3.4 3.4 6.8-7.4',
  dots: 'M7 12h.01M12 12h.01M17 12h.01',
  back: 'M9.5 7L6 10.5 9.5 14M6 10.5h7.5a3.5 3.5 0 010 7H11',
}

/** 原本的元件已被移除時，focus 會回到 `body`，鍵盤的使用者必須從頭開始。仍在其他元件上時不移動。 */
function focusIfLost(element: HTMLElement | null) {
  if (document.activeElement === document.body) element?.focus({ preventScroll: true })
}

export function OrderPanel({ order, offset }: { order: Order; offset: number }) {
  const user = useUser()
  const payment = useStartPayment(order.id)
  const refreshOrder = useRefreshOrder(order.id)
  const [isAsking, setIsAsking] = useState(false)
  const heading = useRef<HTMLHeadingElement>(null)
  const askButton = useRef<HTMLButtonElement>(null)
  const scene = useServerClock(offset, (now) => orderScene(order, now))

  // 只有 Admin 能看到他人的訂單
  const isOwn = order.user.id === user.id
  const cancellation = useCancelOrder(order.id, isOwn)
  const view = isOwn ? sceneView(scene, order) : adminSceneView(scene, order)
  const isBusy = payment.isPending || cancellation.isPending
  const canPay = (scene === 'pending' || scene === 'failed') && isOwn
  const question = isOwn
    ? cancelQuestion(scene, order, isAdmin(user))
    : adminCancelQuestion(scene, order)
  const cancelText = order.status === 'paid' ? '取消並退款' : isOwn ? '取消訂單' : '取消'
  const canReselect = isOwn && (order.status === 'expired' || order.status === 'cancelled')

  // 不可取消時結束確認，否則付款結果出來後會自動出現退款的確認
  if (!isOwn && isAsking && question === null) setIsAsking(false)

  const canAsk = question !== null
  const isConfirming = canAsk && isAsking
  const hasAsked = useRef(false)
  // 取消確認與原本的按鈕互相取代，取消成功後按鈕也會消失，此時改為標題
  useEffect(() => {
    if (isConfirming) hasAsked.current = true
    else if (hasAsked.current) focusIfLost(askButton.current ?? heading.current)
  }, [isConfirming, canAsk])

  const ask = () => {
    setIsAsking(true)
    // 等待付款時不會定時更新，購買人可能已經付款，確認的內容因此不同
    if (!isOwn) refreshOrder()
  }

  return (
    <section className={`${ui.card} ${styles.panel} ${isOwn ? '' : styles.others}`}>
      <div className={styles.title} role="status">
        <svg width="24" height="24" viewBox="0 0 24 24" aria-hidden="true">
          <circle cx="12" cy="12" r="11" fill={view.color} />
          <path
            d={ICONS[view.icon]}
            fill="none"
            stroke="#fff"
            strokeWidth="2.2"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
        <h2 ref={heading} tabIndex={-1}>
          {view.title}
        </h2>
      </div>
      {view.isTimed && <HoldTimer order={order} offset={offset} />}
      {view.amountLabel && (
        <div>
          <div className={ui.secondary}>{view.amountLabel}</div>
          <div className={styles.amount}>{formatMoney(order.total)}</div>
        </div>
      )}
      <p className={styles.body}>{view.body}</p>
      <ActionError action={payment.error ? payment : cancellation} order={order} isOwn={isOwn} />
      <div className={styles.actions}>
        {isConfirming ? (
          <CancelConfirmation
            // 確認的內容改變時，重新延遲後才可按下
            key={question}
            question={question}
            isPending={cancellation.isPending}
            onConfirm={() => {
              payment.reset()
              cancellation.run(order, { onSettled: () => setIsAsking(false) })
            }}
            onDismiss={() => setIsAsking(false)}
          />
        ) : (
          <>
            {canPay && (
              <Button
                type="primary"
                size="large"
                className={styles.main}
                loading={payment.isPending}
                onClick={() => {
                  cancellation.reset()
                  payment.run(order)
                }}
              >
                {scene === 'failed' ? '重新付款' : '付款'} {formatMoney(order.total)}
              </Button>
            )}
            {question && (
              <Button ref={askButton} size="large" disabled={isBusy} onClick={ask}>
                {isOwn ? cancelText : `代為${cancelText}`}
              </Button>
            )}
          </>
        )}
        {view.lockedText && (
          <Button size="large" className={styles.main} disabled>
            {view.lockedText}
          </Button>
        )}
        {canReselect && (
          <Link to={`/events/${order.event.id}`}>
            <Button size="large">重新選位</Button>
          </Link>
        )}
      </div>
    </section>
  )
}

/** 確認按鈕出現後多久才可按下。 */
const CONFIRM_DELAY_MS = 600

interface CancelConfirmationProps {
  question: string
  isPending: boolean
  onConfirm: () => void
  onDismiss: () => void
}

/**
 * 取消前的確認。「確定取消」與原本的按鈕位置重疊，連點兩下會略過確認，
 * 因此短暫延遲後才可按下。
 */
function CancelConfirmation({ question, isPending, onConfirm, onDismiss }: CancelConfirmationProps) {
  const [isReady, setIsReady] = useState(false)
  const dismissButton = useRef<HTMLButtonElement>(null)
  // 「確定取消」此時還不能按下，也不應成為預設的選擇
  useEffect(() => focusIfLost(dismissButton.current), [])
  useEffect(() => {
    const timer = setTimeout(() => setIsReady(true), CONFIRM_DELAY_MS)
    return () => clearTimeout(timer)
  }, [])
  return (
    <div className={styles.ask}>
      <strong>{question}</strong>
      <div>
        <Button type="primary" danger disabled={!isReady} loading={isPending} onClick={onConfirm}>
          確定取消
        </Button>
        <Button ref={dismissButton} disabled={isPending} onClick={onDismiss}>
          保留訂單
        </Button>
      </div>
    </div>
  )
}

function HoldTimer({ order, offset }: { order: Order; offset: number }) {
  const seconds = useServerClock(offset, (now) => secondsUntil(order.hold_expires_at, now))
  // 保留時間可調整（B1），因此由訂單計算，不假設為 5 分鐘
  const total = (Date.parse(order.hold_expires_at) - Date.parse(order.created_at)) / 1000
  const percent = total > 0 ? Math.min(100, (seconds / total) * 100) : 0
  return (
    <div className={`${ui.stack} ${seconds <= 60 ? styles.urgent : ''}`} style={{ gap: 8 }}>
      <span className={ui.secondary}>座位保留時間</span>
      <span role="timer" className={`${styles.timer} ${ui.number}`}>
        {formatDuration(seconds)}
      </span>
      <div className={styles.track} aria-hidden="true">
        <div className={styles.bar} style={{ width: `${percent}%` }} />
      </div>
    </div>
  )
}

interface FailedAction {
  error: Error | null
  /** 送出時畫面上的訂單。 */
  variables: Order | undefined
}

const STATUS_NAMES: Record<OrderStatus, string> = {
  pending_payment: '等待付款',
  payment_processing: '正在付款',
  paid: '完成付款',
  cancelled: '取消',
  expired: '逾時',
}

interface ActionErrorProps {
  action: FailedAction
  order: Order
  isOwn: boolean
}

/** 購買人同時進行的操作，使代為取消沒有執行。之後狀態可能再改變，因此只說明當時的原因。 */
const NOT_CANCELLED: Record<string, string> = {
  [PAYMENT_COMPLETED]: '購買人剛才已完成付款，取消時需要全額退款。',
  payment_in_progress: '購買人剛才開始付款，等待付款結果期間無法取消。',
  order_expired: '訂單的保留時間剛才已到，不需要取消。',
}

/** 操作失敗後已重新取得訂單，因此以最新的狀態決定要顯示的內容。 */
function ActionError({ action, order, isOwn }: ActionErrorProps) {
  const { error, variables: shown } = action
  if (error === null || shown === undefined) return null
  const isUpdated = stateOf(shown) !== stateOf(order)
  if (hasCode(error, 'order_state_conflict')) {
    if (error.details.status !== order.status) return null
    const status = STATUS_NAMES[order.status]
    return (
      <NoticeBox
        notice={{
          tone: 'warning',
          title: '訂單狀態已改變',
          body: `這筆訂單已經${status}，無法執行此操作。畫面已更新為最新狀態。`,
        }}
      />
    )
  }
  if (!isOwn && hasCode(error, ...Object.keys(NOT_CANCELLED))) {
    if (order.status === 'cancelled') return null
    return (
      <NoticeBox
        notice={{
          tone: 'warning',
          title: '這次沒有取消訂單',
          body: `${NOT_CANCELLED[error.code]}${isUpdated ? '畫面已更新為最新狀態。' : '正在取得最新的狀態，請稍候。'}`,
        }}
      />
    )
  }
  // 訂單已經改變時，由面板說明目前的狀態。例如付款已送達但沒有收到回應，不可再顯示連線失敗
  if (isUpdated) return null
  if (hasCode(error, 'order_expired', 'payment_in_progress')) {
    return (
      <NoticeBox
        notice={{ tone: 'warning', title: '訂單狀態已改變', body: '正在取得最新的狀態，請稍候。' }}
      />
    )
  }
  if (isOwn && hasCode(error, 'cancellation_not_allowed')) {
    return (
      <NoticeBox
        notice={{
          tone: 'warning',
          title: '售票已結束，無法自行取消',
          body: '如需退款，請聯絡管理員代為處理。',
        }}
      />
    )
  }
  return <ErrorNotice error={error} />
}
