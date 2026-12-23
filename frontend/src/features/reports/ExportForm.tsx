import { App, Button, Select } from 'antd'
import { useState } from 'react'

import { fieldErrors, hasCode } from '@/api/errors'
import { isAdmin, useUser } from '@/features/auth/session'
import { ErrorNotice } from '@/shared/errors/NoticeBox'
import { formatDateTime } from '@/shared/format'
import ui from '@/shared/ui.module.css'

import type { useCreateExport } from './queries'
import styles from './ReportsPage.module.css'
import { DEFAULT_TIMEZONE, TIMEZONES } from './timezones'

const MESSAGE_KEY = 'export'
const OPTIONS = TIMEZONES.map((value) => ({ value, label: value }))

interface ExportFormProps {
  create: ReturnType<typeof useCreateExport>
  /** 目前列表中未完成的數量。 */
  unfinished: number
  onStart: () => void
}

export function ExportForm({ create, unfinished, onStart }: ExportFormProps) {
  const user = useUser()
  const { message } = App.useApp()
  const [timezone, setTimezone] = useState(DEFAULT_TIMEZONE)
  // 送出後看過的最大數量。送出時列表可能還沒載入，或不含其他裝置建立的匯出，因此不可只記錄當時的數量
  const [peak, setPeak] = useState(0)
  if (unfinished > peak) setPeak(unfinished)
  // 瀏覽器與後端的時區清單可能不同
  const isRejected = fieldErrors(create.error).some(({ field }) => field === 'timezone')
  // 其中一個已完成或刪除後，「已達上限」的說明就不再正確。
  // Admin 的列表包含其他人的匯出，無法得知是誰的，因此等到全部結束
  const isOutdated =
    hasCode(create.error, 'too_many_exports') &&
    unfinished < peak &&
    (!isAdmin(user) || unfinished === 0)

  const start = () => {
    onStart()
    setPeak(unfinished)
    // 前一次的結果可能與這次矛盾，例如「已開始匯出」與「已達上限」同時出現
    message.destroy(MESSAGE_KEY)
    create.mutate(timezone, {
      onSuccess: ({ job, isNew }) =>
        void message.open(
          isNew
            ? { key: MESSAGE_KEY, type: 'success', content: '已開始匯出，完成後即可下載' }
            : {
                key: MESSAGE_KEY,
                type: 'info',
                content: `相同的匯出尚未完成，沒有另外建立：${formatDateTime(job.created_at)} 建立，${job.timezone}`,
                duration: 6,
              },
        ),
    })
  }

  return (
    <section className={`${ui.card} ${ui.stack} ${styles.form}`}>
      <h2>匯出 Excel</h2>
      {create.error && !isRejected && !isOutdated && <ErrorNotice error={create.error} />}
      <div className={styles.fields}>
        <div className={styles.field}>
          <label htmlFor="report-timezone">報表使用的時區</label>
          <Select
            id="report-timezone"
            value={timezone}
            options={OPTIONS}
            disabled={create.isPending}
            status={isRejected ? 'error' : undefined}
            showSearch={{
              // 名稱以底線分隔，例如 America/New_York
              filterOption: (input, option) =>
                option !== undefined &&
                option.value.toLowerCase().includes(input.trim().toLowerCase().replaceAll(' ', '_')),
            }}
            onChange={(value) => {
              setTimezone(value)
              if (create.error) create.reset()
            }}
          />
        </div>
        <Button type="primary" loading={create.isPending} onClick={start}>
          開始匯出
        </Button>
      </div>
      {isRejected && (
        <span role="alert" className={styles.rejected}>
          系統不支援 {timezone}，請改選其他時區，例如 Asia/Taipei 或 UTC。
        </span>
      )}
      <span className={ui.secondary}>
        包含摘要、區域彙總與訂單明細三個工作表。訂單明細含有買家的 Email，請妥善保管。
      </span>
    </section>
  )
}
