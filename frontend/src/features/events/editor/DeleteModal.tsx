import { hasCode } from '@/api/errors'
import type { EventContent } from '@/api/types'
import { ConfirmModal } from '@/shared/ConfirmModal'

import { useDeleteEvent } from '../queries'

interface DeleteModalProps {
  event: EventContent
  onDeleted: () => void
  onViewImport: () => void
  onClose: () => void
}

/** 刪除前的確認（U22）。API 不提供是否已有訂單，因此刪除失敗後才說明（U20）。 */
export function DeleteModal({ event, onDeleted, onViewImport, onClose }: DeleteModalProps) {
  const remove = useDeleteEvent(event.id)
  // 有過訂單的活動永遠無法刪除（E4）
  const canConfirm = !hasCode(remove.error, 'event_has_orders', 'forbidden')
  return (
    <ConfirmModal
      open
      title="要刪除這場活動嗎？"
      description={event.title}
      warning="此動作無法復原。"
      effects={[
        { title: '座位、匯入紀錄與報表會一併刪除', body: '需要保留的報表請先下載。' },
        { title: '有過訂單的活動無法刪除', body: '包含已取消與逾時的訂單。' },
      ]}
      okText="刪除活動"
      cancelText={canConfirm ? '保留活動' : '關閉'}
      canConfirm={canConfirm}
      isPending={remove.isPending}
      error={remove.error}
      errorAction={
        hasCode(remove.error, 'import_in_progress') && (
          <button type="button" onClick={onViewImport}>
            查看匯入進度
          </button>
        )
      }
      onConfirm={() => remove.run(undefined, { onSuccess: onDeleted })}
      onCancel={onClose}
    />
  )
}
