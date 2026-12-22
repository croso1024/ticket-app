import type { ReactNode } from 'react'

import { ApiError } from '@/api/errors'

import { describeError, type Notice } from './messages'
import styles from './NoticeBox.module.css'

/** 設計稿的提示方塊。`children` 放置連結或按鈕。 */
export function NoticeBox({ notice, children }: { notice: Notice; children?: ReactNode }) {
  return (
    <div
      role={notice.tone === 'info' ? 'status' : 'alert'}
      className={`${styles.box} ${styles[notice.tone]}`}
    >
      <strong>{notice.title}</strong>
      <span>{notice.body}</span>
      {children}
    </div>
  )
}

export function ErrorNotice({ error, children }: { error: unknown; children?: ReactNode }) {
  const notice = describeError(error)
  const requestId = notice.showRequestId && error instanceof ApiError ? error.requestId : null
  return (
    <NoticeBox notice={notice}>
      {requestId && <span className={styles.requestId}>編號：{requestId}</span>}
      {children}
    </NoticeBox>
  )
}
