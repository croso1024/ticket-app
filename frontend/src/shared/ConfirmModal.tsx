import { Modal } from 'antd'

import { ErrorNotice } from './errors/NoticeBox'
import styles from './ConfirmModal.module.css'
import ui from './ui.module.css'

interface ConfirmModalProps {
  open: boolean
  title: string
  /** 操作的對象，讓使用者確認沒有選錯。 */
  description: string
  warning: string
  effects: { title: string; body: string }[]
  okText: string
  cancelText: string
  isPending: boolean
  error: unknown
  onConfirm: () => void
  onCancel: () => void
}

/** 無法復原的操作的確認視窗。失敗時保留視窗並顯示原因。 */
export function ConfirmModal({
  open,
  title,
  description,
  warning,
  effects,
  okText,
  cancelText,
  isPending,
  error,
  onConfirm,
  onCancel,
}: ConfirmModalProps) {
  return (
    <Modal
      open={open}
      title={title}
      okText={okText}
      cancelText={cancelText}
      okButtonProps={{ danger: true }}
      cancelButtonProps={{ disabled: isPending }}
      confirmLoading={isPending}
      // 避免誤觸：只能由按鈕關閉
      mask={{ closable: false }}
      closable={false}
      onOk={onConfirm}
      onCancel={onCancel}
    >
      <div className={ui.stack}>
        <span className={ui.secondary}>{description}</span>
        <div className={styles.warning}>{warning}</div>
        <dl className={styles.effects}>
          {effects.map((effect) => (
            <div key={effect.title}>
              <dt>{effect.title}</dt>
              <dd>{effect.body}</dd>
            </div>
          ))}
        </dl>
        {error != null && <ErrorNotice error={error} />}
      </div>
    </Modal>
  )
}
