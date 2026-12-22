import { Link } from 'react-router'

import { hasCode } from '@/api/errors'
import type { SeatSelection } from '@/api/orders'
import type { EventContent } from '@/api/types'
import { PreviousOrderFound } from '@/features/orders/orderPlacer'
import type { SeatName } from '@/features/seats/useSeats'
import type { Notice } from '@/shared/errors/messages'
import { ErrorNotice, NoticeBox } from '@/shared/errors/NoticeBox'
import { formatDateTime, formatSeat, MAX_SEATS } from '@/shared/format'

interface PurchaseErrorProps {
  error: Error
  event: EventContent
  /** 失敗的那一次送出的內容。 */
  selection: SeatSelection
  seatNames: ReadonlyMap<number, SeatName>
}

/** 座位的名稱。配置中沒有的座位略過。 */
export function namesOf(ids: readonly unknown[], names: ReadonlyMap<number, SeatName>): string[] {
  return ids.flatMap((id) => {
    const seat = names.get(id as number)
    return seat ? [formatSeat(seat)] : []
  })
}

export function PurchaseError({ error, event, selection, seatNames }: PurchaseErrorProps) {
  if (error instanceof PreviousOrderFound) {
    return (
      <NoticeBox
        notice={{
          tone: 'warning',
          title: '上一次的請求已經鎖定座位',
          body: '當時沒有收到回應，但訂單已經建立。這次沒有再鎖定其他座位。',
        }}
      >
        <Link to={`/orders/${error.orderId}`}>前往付款</Link>
      </NoticeBox>
    )
  }
  if (hasCode(error, 'seats_unavailable')) {
    return <NoticeBox notice={seatsUnavailable(error.details, selection, seatNames)} />
  }
  if (hasCode(error, 'purchase_limit_exceeded')) {
    const { limit = MAX_SEATS, remaining } = error.details
    const rest = typeof remaining === 'number' ? `你還可以購買 ${remaining} 張。` : ''
    return (
      <NoticeBox
        notice={{
          tone: 'error',
          title: '超過購票上限',
          body: `每人在每場活動最多 ${String(limit)} 張，鎖定中的座位也計入。${rest}`,
        }}
      >
        <Link to="/orders">查看我的訂單</Link>
      </NoticeBox>
    )
  }
  if (hasCode(error, 'sale_not_open')) {
    return <NoticeBox notice={saleNotOpen(error.details.reason, event)} />
  }
  if (hasCode(error, 'idempotency_in_progress')) {
    return (
      <NoticeBox
        notice={{
          tone: 'warning',
          title: '尚未確認下單結果',
          body: '上一次的請求仍在處理。請再按一次鎖定以繼續確認，不會重複鎖定座位。',
        }}
      />
    )
  }
  if (hasCode(error, 'idempotency_key_required', 'idempotency_key_reused')) {
    return (
      <NoticeBox
        notice={{ tone: 'error', title: '無法送出訂單', body: '請重新整理頁面後再試一次。' }}
      >
        <button type="button" onClick={() => window.location.reload()}>
          重新整理
        </button>
      </NoticeBox>
    )
  }
  return <ErrorNotice error={error} />
}

function seatsUnavailable(
  details: Readonly<Record<string, unknown>>,
  selection: SeatSelection,
  seatNames: ReadonlyMap<number, SeatName>,
): Notice {
  if ('quantity' in selection) {
    return {
      tone: 'error',
      title: `${selection.zone_code} 區的座位不足 ${selection.quantity} 個`,
      body: '這次沒有鎖定任何座位，可以減少張數或改選其他區域。',
    }
  }
  const ids = Array.isArray(details.seat_ids) ? details.seat_ids : []
  const names = namesOf(ids, seatNames)
  return {
    tone: 'error',
    title: '座位剛被其他人鎖定',
    body: `${names.length > 0 ? names.join('、') : '部分座位'}已無法選取。這次沒有鎖定任何座位，請重新選擇後再送出。`,
  }
}

function saleNotOpen(reason: unknown, event: EventContent): Notice {
  switch (reason) {
    case 'not_started':
      return {
        tone: 'warning',
        title: '尚未開賣',
        body: `${formatDateTime(event.sale_starts_at)} 開賣，時間到會自動開放選位。`,
      }
    case 'not_published':
      return { tone: 'warning', title: '活動尚未發布', body: '發布後才能購票。' }
    default:
      return {
        tone: 'warning',
        title: '售票已結束',
        body: '這場活動已停止販售。已鎖定的座位仍可在保留期限內付款。',
      }
  }
}
