import { Button, Spin } from 'antd'
import type { ReactNode } from 'react'
import { Link } from 'react-router'

import { hasCode } from '@/api/errors'

import { ErrorNotice } from './errors/NoticeBox'
import styles from './PageState.module.css'

export function PageLoading() {
  return (
    <div className={styles.loading}>
      <Spin size="large" aria-label="載入中" />
    </div>
  )
}

export function PageMessage({ children }: { children: ReactNode }) {
  return <main className={styles.message}>{children}</main>
}

/** 整頁的內容無法取得時使用。 */
export function PageError({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const canRetry = onRetry && !hasCode(error, 'not_found', 'forbidden', 'validation_failed')
  return (
    <PageMessage>
      <ErrorNotice error={error}>{!canRetry && <Link to="/events">回到活動列表</Link>}</ErrorNotice>
      {canRetry && <Button onClick={onRetry}>再試一次</Button>}
    </PageMessage>
  )
}
