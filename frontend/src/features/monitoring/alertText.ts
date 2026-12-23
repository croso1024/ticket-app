import type { Alert, AlertRule } from '@/api/types'
import { formatNumber, formatPercent } from '@/shared/format'

interface RuleText {
  title: string
  /** 顯示在狀態列，說明使用者受到的影響。 */
  impact: string
  describe: (alert: Alert) => string
}

/** 同時有多項告警時，狀態列顯示排在最前面的影響。 */
const RULES: Record<AlertRule, RuleText> = {
  error_rate: {
    title: '系統錯誤率過高',
    impact: '使用者的操作可能失敗',
    describe: ({ value, threshold }) =>
      `全站目前 ${formatPercent(value)}，超過 ${formatPercent(threshold)}。`,
  },
  purchase_failure_rate: {
    title: '購票失敗率過高',
    impact: '使用者可能買不到票',
    describe: (alert) =>
      `${targetName(alert)}目前 ${formatPercent(alert.value)}，超過 ${formatPercent(alert.threshold)}。` +
      '仍有可購買的座位，但多數人下單時座位已被搶走。',
  },
  late_payment_rate: {
    title: '付款太晚的比率過高',
    impact: '使用者付款後可能拿不到票',
    describe: ({ value, threshold }) =>
      `${formatPercent(value)} 的付款在訂單逾時後才成功，超過 ${formatPercent(threshold)}。這些款項會自動退款。`,
  },
  latency_p95: {
    title: '回應延遲過高',
    impact: '使用者可能等待很久',
    describe: ({ value, threshold }) =>
      `全站的 p95 目前 ${formatNumber(Math.round(value))} ms，超過 ${formatNumber(threshold)} ms。`,
  },
  background_stalled: {
    title: '背景工作停滯',
    impact: '訂單或座位可能延遲更新',
    describe: ({ target, value, threshold }) => {
      const task = TASKS[target]
      return (
        `${task?.waiting ?? target}已等待 ${formatNumber(Math.ceil(value))} 秒，` +
        `超過 ${formatNumber(threshold)} 秒。${task?.effect ?? ''}`
      )
    },
  },
}

const TASKS: Record<string, { name: string; waiting: string; effect: string }> = {
  release_expired_orders: {
    name: '釋放逾時的訂單',
    waiting: '過期未處理的訂單',
    effect: '這些座位尚未回到座位圖。',
  },
  number_seat_events: {
    name: '座位的即時更新',
    waiting: '座位的變化',
    effect: '座位圖尚未顯示這些變化。',
  },
  query_payment_results: {
    name: '查詢付款結果',
    waiting: '尚未確認結果的付款',
    effect: '這些訂單仍顯示為付款處理中。',
  },
  refund_payments: { name: '退款', waiting: '待執行的退款', effect: '使用者尚未收到退款。' },
  import_seats: { name: '座位匯入', waiting: '待執行的匯入', effect: '這些座位尚未建立。' },
  export_orders: { name: '報表匯出', waiting: '待執行的匯出', effect: '這些報表尚未產生。' },
}

function targetName({ target, event }: Alert): string {
  if (target === 'system') return '全站'
  return event?.title ?? TASKS[target]?.name ?? target
}

export const alertTitle = (alert: Alert) => RULES[alert.rule].title
export const alertBody = (alert: Alert) => RULES[alert.rule].describe(alert)
export const resolvedTitle = (alert: Alert) => `${alertTitle(alert)}，${targetName(alert)}`

/** 最需要注意的影響。沒有告警時為 null。 */
export function mainImpact(alerts: readonly Alert[]): string | null {
  const rules = Object.keys(RULES) as AlertRule[]
  const rule = rules.find((name) => alerts.some((alert) => alert.rule === name))
  return rule ? RULES[rule].impact : null
}
