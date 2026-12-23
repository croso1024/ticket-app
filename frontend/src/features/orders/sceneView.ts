import type { OrderContent } from '@/api/types'
import { formatDateTime, formatMoney } from '@/shared/format'

import type { OrderScene } from './orderState'

type Icon = 'clock' | 'cross' | 'check' | 'dots' | 'back'

export interface SceneView {
  color: string
  icon: Icon
  title: string
  body: string
  /** 顯示鎖位的倒數。 */
  isTimed?: boolean
  amountLabel?: string
  /** 取代付款按鈕、不可按的文字。 */
  lockedText?: string
}

const BLUE = '#1D5FD1'
const RED = '#C4210F'
const GREY = '#5A6270'
const AMBER = '#9A5200'
const GREEN = '#1B7A43'

/** 訂單在各種狀態下的文字，取自設計稿。 */
export function sceneView(scene: OrderScene, order: OrderContent): SceneView {
  const ended = order.status === 'expired' ? '訂單已逾時' : '訂單已取消'
  switch (scene) {
    case 'pending':
      return {
        color: BLUE,
        icon: 'clock',
        title: '座位已鎖定，等待付款',
        body: '請在時間內完成付款，逾時後座位會釋出給其他人。',
        isTimed: true,
      }
    case 'failed':
      return {
        color: RED,
        icon: 'cross',
        title: '付款失敗，可再試一次',
        body: '座位仍為你保留，但期限不會延長。',
        isTimed: true,
      }
    case 'processing':
      return {
        color: BLUE,
        icon: 'dots',
        title: '付款處理中',
        body: '請稍候，不需要重新送出。等待付款結果期間無法取消訂單。',
        isTimed: true,
        lockedText: '等待付款結果',
      }
    case 'confirming':
      return {
        color: GREY,
        icon: 'clock',
        title: '保留時間已到',
        body: '正在向系統確認訂單狀態，請稍候。',
        isTimed: true,
        lockedText: '確認中',
      }
    case 'paid':
      return {
        color: GREEN,
        icon: 'check',
        title: '購票完成',
        body: `售票結束（${formatDateTime(order.event.sale_ends_at)}）前可以取消並全額退款，包含服務費。`,
        amountLabel: '已付款',
      }
    case 'paid_ended':
      return {
        color: GREEN,
        icon: 'check',
        title: '購票完成',
        body: '售票已結束，無法自行取消這筆訂單。如需退款，請聯絡管理員代為處理。',
        amountLabel: '已付款',
      }
    case 'checking':
      return {
        color: AMBER,
        icon: 'dots',
        title: `${ended}，正在確認付款結果`,
        body: '座位已釋出。若這筆付款已扣款，系統會自動全額退款，你不需要做任何事。',
      }
    case 'refunding':
      return {
        color: AMBER,
        icon: 'back',
        title: `${ended}，退款處理中`,
        body: '座位已釋出。退款會自動完成，若暫時失敗，系統會持續重試。',
        amountLabel: '退款金額',
      }
    case 'refunded':
      return {
        color: GREEN,
        icon: 'back',
        title: `${ended}，已全額退款`,
        body: '這筆訂單已結束，購票額度已恢復。',
        amountLabel: '退款金額',
      }
    case 'expired':
      return {
        color: GREY,
        icon: 'clock',
        title: '訂單已逾時',
        body: '未在期限內完成付款，座位已釋出。沒有扣款，購票額度已恢復。',
      }
    case 'cancelled':
      return {
        color: GREY,
        icon: 'cross',
        title: '訂單已取消',
        body: '座位已釋出。沒有扣款，購票額度已恢復。',
      }
  }
}

/** Admin 查看他人的訂單時，與購買人不同的文字。每種狀態都必須提供說明，避免顯示給購買人的內容。 */
const ADMIN_TEXTS: Record<
  OrderScene,
  (order: OrderContent) => Pick<SceneView, 'body'> & Partial<SceneView>
> = {
  pending: () => ({
    title: '等待購買人付款',
    body: '只有購買人可以付款，逾時後座位會自動釋出。',
  }),
  failed: () => ({
    title: '付款失敗，等待購買人重試',
    body: '座位仍為購買人保留，但期限不會延長。',
  }),
  processing: () => ({ body: '等待付款結果期間無法取消訂單。' }),
  confirming: () => ({ body: '正在向系統確認訂單狀態，請稍候。' }),
  paid: (order) => ({
    title: '已付款',
    amountLabel: '付款金額',
    body: `售票結束（${formatDateTime(order.event.sale_ends_at)}）前，購買人可以自行取消。代為取消時會全額退款，包含服務費。`,
  }),
  paid_ended: () => ({
    title: '已付款，售票已結束',
    amountLabel: '付款金額',
    body: '購買人已無法自行取消，只能由管理員代為處理。代為取消時會全額退款，包含服務費。',
  }),
  checking: () => ({ body: '座位已釋出。若這筆付款已扣款，系統會自動全額退款，不需要處理。' }),
  refunding: () => ({ body: '座位已釋出。退款會自動完成，若暫時失敗，系統會持續重試。' }),
  refunded: () => ({ body: '這筆訂單已結束，購買人的購票額度已恢復。' }),
  expired: () => ({
    body: '購買人未在期限內完成付款，座位已釋出。沒有扣款，購票額度已恢復。',
  }),
  cancelled: () => ({ body: '座位已釋出。沒有扣款，購買人的購票額度已恢復。' }),
}

export const adminSceneView = (scene: OrderScene, order: OrderContent): SceneView => ({
  ...sceneView(scene, order),
  ...ADMIN_TEXTS[scene](order),
})

/** 取消前的確認文字。不可取消的狀態為 `null`。 */
export function cancelQuestion(scene: OrderScene, order: OrderContent, isAdmin: boolean): string | null {
  switch (scene) {
    case 'pending':
    case 'failed':
      return '取消後座位會立即釋出，要取消嗎？'
    case 'paid':
      return refundQuestion(order)
    case 'paid_ended':
      // Admin 不受售票期間限制（A11）
      return isAdmin ? refundQuestion(order) : null
    default:
      return null
  }
}

/** Admin 代為取消前的確認文字。 */
export function adminCancelQuestion(scene: OrderScene, order: OrderContent): string | null {
  switch (scene) {
    case 'pending':
    case 'failed':
      return '取消後座位會立即釋出。要代為取消嗎？'
    // 不受售票期間限制（A11）
    case 'paid':
    case 'paid_ended':
      return `將退款 ${formatMoney(order.total)} 給購買人，座位會立即釋出。要代為取消嗎？`
    default:
      return null
  }
}

const refundQuestion = (order: OrderContent) =>
  `將退款 ${formatMoney(order.total)}，座位會立即釋出。要取消嗎？`
