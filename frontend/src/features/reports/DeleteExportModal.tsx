import { App } from 'antd'

import type { ExportJob } from '@/api/types'
import { isAdmin, useUser } from '@/features/auth/session'
import { ConfirmModal } from '@/shared/ConfirmModal'
import { formatDateTime } from '@/shared/format'

import { isUnfinished, STATE_NAMES, useExportState } from './exportState'
import { useDeleteExport } from './queries'

const UNFINISHED_TEXT = {
  title: '要停止並刪除這個匯出嗎？',
  effect: {
    title: '停止產生並刪除紀錄',
    body: '刪除後立即釋出建立者的一個匯出名額，需要時可以重新匯出。',
  },
  okText: '停止並刪除',
  cancelText: '保留匯出',
}

const FINISHED_TEXT = {
  title: '要刪除這份報表嗎？',
  effect: {
    title: '檔案與紀錄會一併刪除',
    body: '已經下載的檔案不受影響，需要時可以重新匯出。',
  },
  okText: '刪除報表',
  cancelText: '保留報表',
}

const OTHERS_WARNING = {
  title: '這可能是其他人建立的匯出',
  body: '系統不提供建立者，刪除前請先確認。',
}

interface DeleteExportModalProps {
  open: boolean
  job: ExportJob
  offset: number
  onClose: () => void
}

export function DeleteExportModal({ open, job, offset, onClose }: DeleteExportModalProps) {
  const user = useUser()
  const { message } = App.useApp()
  const remove = useDeleteExport(job.event_id)
  const state = useExportState(job, offset)
  const text = isUnfinished(job) ? UNFINISHED_TEXT : FINISHED_TEXT

  return (
    <ConfirmModal
      open={open}
      title={text.title}
      description={`${formatDateTime(job.created_at)} 建立，${job.timezone}，${STATE_NAMES[state]}`}
      warning="此動作無法復原。"
      effects={[text.effect, ...(isAdmin(user) ? [OTHERS_WARNING] : [])]}
      okText={text.okText}
      cancelText={text.cancelText}
      isPending={remove.isPending}
      error={remove.error}
      onConfirm={() =>
        remove.mutate(job.id, {
          onSuccess: () => {
            void message.success('已刪除匯出')
            onClose()
          },
        })
      }
      onCancel={() => {
        remove.reset()
        onClose()
      }}
    />
  )
}
