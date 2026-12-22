import type { SaleStatus } from '@/api/types'

import styles from './EventPage.module.css'

const NAMES: Record<SaleStatus | 'unavailable' | 'sold_out', string> = {
  not_published: '草稿',
  not_started: '尚未開賣',
  on_sale: '販售中',
  ended: '售票結束',
  // 以下由座位狀態判斷，API 沒有對應的售票狀態
  unavailable: '暫無座位',
  sold_out: '已售完',
}

export function SaleBadge({ state }: { state: keyof typeof NAMES }) {
  return (
    <span className={`${styles.badge} ${state === 'on_sale' ? styles.onSale : ''}`}>
      {NAMES[state]}
    </span>
  )
}
