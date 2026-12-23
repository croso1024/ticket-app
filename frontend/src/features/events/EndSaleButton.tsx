import { Button } from 'antd'
import { useState } from 'react'

import type { EventContent, SaleStatus } from '@/api/types'
import { ConfirmModal } from '@/shared/ConfirmModal'
import { formatDateTime } from '@/shared/format'

import { useEndSale } from './queries'

/** 提前結束售票（E3）。尚未開賣的活動也可以使用。只供 Admin 使用。 */
export function EndSaleButton({ event, phase }: { event: EventContent; phase: SaleStatus }) {
  const [isAsking, setIsAsking] = useState(false)
  const endSale = useEndSale(event.id)
  if (phase !== 'on_sale' && phase !== 'not_started') return null

  const close = () => {
    setIsAsking(false)
    endSale.reset()
  }
  return (
    <>
      <Button danger onClick={() => setIsAsking(true)}>
        提前結束售票
      </Button>
      <ConfirmModal
        open={isAsking}
        title="要提前結束售票嗎？"
        description={`${event.title}，原定 ${formatDateTime(event.sale_ends_at)} 結束`}
        warning="此動作無法復原，結束後不能重新開賣。"
        effects={[
          {
            title: '使用者無法自行取消已付款訂單',
            body: '需要退款時，只能由 Admin 代為取消。',
          },
          { title: '未付款的訂單不受影響', body: '使用者仍可在保留期限內付款或取消。' },
          {
            title: phase === 'not_started' ? '這場活動將不會開賣' : '立即停止接受新訂單',
            body: '結束時間會改為現在。',
          },
        ]}
        okText="結束售票"
        cancelText="繼續販售"
        isPending={endSale.isPending}
        error={endSale.error}
        onConfirm={() => endSale.mutate()}
        onCancel={close}
      />
    </>
  )
}
