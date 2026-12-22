import { Button, Modal } from 'antd'
import { useState } from 'react'

import type { EventContent, SaleStatus } from '@/api/types'
import { ErrorNotice } from '@/shared/errors/NoticeBox'
import { formatDateTime } from '@/shared/format'
import ui from '@/shared/ui.module.css'

import styles from './EndSaleButton.module.css'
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
      <Modal
        open={isAsking}
        title="要提前結束售票嗎？"
        okText="結束售票"
        cancelText="繼續販售"
        okButtonProps={{ danger: true }}
        cancelButtonProps={{ disabled: endSale.isPending }}
        confirmLoading={endSale.isPending}
        // 避免誤觸：只能由按鈕關閉
        mask={{ closable: false }}
        closable={false}
        onOk={() => endSale.mutate()}
        onCancel={close}
      >
        <div className={ui.stack}>
          <span className={ui.secondary}>
            {event.title}，原定 {formatDateTime(event.sale_ends_at)} 結束
          </span>
          <div className={styles.warning}>此動作無法復原，結束後不能重新開賣。</div>
          <dl className={styles.effects}>
            <dt>使用者無法自行取消已付款訂單</dt>
            <dd>需要退款時，只能由 Admin 代為取消。</dd>
            <dt>未付款的訂單不受影響</dt>
            <dd>使用者仍可在保留期限內付款或取消。</dd>
            <dt>{phase === 'not_started' ? '這場活動將不會開賣' : '立即停止接受新訂單'}</dt>
            <dd>結束時間會改為現在。</dd>
          </dl>
          {endSale.error && <ErrorNotice error={endSale.error} />}
        </div>
      </Modal>
    </>
  )
}
