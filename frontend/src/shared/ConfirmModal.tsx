import { Modal } from 'antd'
import type { ReactNode } from 'react'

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
  /** 失敗後的下一步，顯示在原因之下。 */
  errorAction?: ReactNode
  /** 取代 `error` 的共用說明。 */
  errorNotice?: ReactNode
  /** 依目前的狀態另外提醒的內容，顯示在 `warning` 之下。 */
  children?: ReactNode
  /** 確認按鈕使用紅色。無法復原但不會刪除或中止的操作為 `false`。 */
  isDanger?: boolean
  isConfirmDisabled?: boolean
  /** 重試也不會成功時為 `false`，只留下關閉的按鈕。 */
  canConfirm?: boolean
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
  errorAction,
  errorNotice,
  children,
  isDanger = true,
  isConfirmDisabled = false,
  canConfirm = true,
  onConfirm,
  onCancel,
}: ConfirmModalProps) {
  return (
    <Modal
      open={open}
      title={title}
      okText={okText}
      cancelText={cancelText}
      okButtonProps={{
        danger: isDanger,
        disabled: isConfirmDisabled,
        ...(!canConfirm && { style: { display: 'none' } }),
      }}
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
        {children}
        <dl className={styles.effects}>
          {effects.map((effect) => (
            <div key={effect.title}>
              <dt>{effect.title}</dt>
              <dd>{effect.body}</dd>
            </div>
          ))}
        </dl>
        {errorNotice ??
          (error != null && <ErrorNotice error={error}>{errorAction}</ErrorNotice>)}
      </div>
    </Modal>
  )
}
